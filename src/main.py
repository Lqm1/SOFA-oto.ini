import pathlib
import sys
import tomllib
from collections import Counter
from math import isfinite
from typing import Literal, Protocol, cast

import click
import lightning as pl
import torch
import tqdm
import utaupy

from oto_generation import (
    Phrase,
    VoicebankFormat,
    aligned_phrases,
    estimate_bpm,
    generate_timings,
    milliseconds,
)

SOURCE_DIR = pathlib.Path(__file__).resolve().parent


class OtoEntry(Protocol):
    """The fields accepted by utaupy's Oto serializer."""

    filename: str
    alias: str
    offset: float
    overlap: float
    preutterance: float
    consonant: float
    cutoff: float


def positive_bpm(value: str) -> float:
    try:
        bpm = float(value)
    except ValueError as error:
        raise click.BadParameter("Enter a positive BPM.") from error
    if not isfinite(bpm) or bpm <= 0 or not isfinite(60_000 / bpm):
        raise click.BadParameter("Enter a positive BPM.")
    return bpm


with (SOURCE_DIR.parent / "pyproject.toml").open("rb") as f:
    pyproject = tomllib.load(f)


@click.command()
@click.version_option(version=pyproject["project"]["version"])
@click.argument("voicebank_dir_str", type=click.Path(exists=True, file_okay=False))
def main(voicebank_dir_str: str):
    print(
        f"SOFA oto.ini {pyproject['project']['version']} - Use SOFA to estimate oto.ini."
    )
    print()

    voicebank_dir = pathlib.Path(voicebank_dir_str)
    voicebank_wav_files = sorted(voicebank_dir.glob("*.wav"))
    if len(voicebank_wav_files) == 0:
        raise click.ClickException("No WAV files found in the specified folder.")

    # SOFA uses absolute imports from its own source tree.
    sofa_path = str(SOURCE_DIR / "SOFA")
    if sofa_path not in sys.path:
        sys.path.append(sofa_path)

    from modules.AP_detector import LoudnessSpectralcentroidAPDetector
    from modules.task.forced_alignment import LitForcedAlignmentTask
    from modules.utils.export_tool import Exporter
    from modules.utils.post_processing import post_processing

    from g2p import PyOpenJTalkG2P, transcription_from_filename, transcription_tokens

    format_ = click.prompt(
        "Output format",
        type=click.Choice[VoicebankFormat | Literal["labels"]](
            ("cv", "cvvc", "vcv", "labels"),
            case_sensitive=False,
        ),
        default="vcv",
    )
    suffix = ""
    limit = None
    if format_ != "labels":
        suffix = input("Alias suffix (leave blank for none): ")
        if "," in suffix:
            raise click.ClickException("The alias suffix cannot contain a comma.")
        if click.confirm("Number duplicate aliases?"):
            limit = click.prompt(
                "Maximum entries per alias",
                type=click.IntRange(min=1),
                default=100,
            )

    print()
    print("Phase 1: Preparing SOFA transcriptions...")
    print()

    graphemes = []
    for wav_path in tqdm.tqdm(voicebank_wav_files):
        transcription = wav_path.with_suffix(".lab")
        try:
            with transcription.open("x", encoding="utf-8") as file:
                file.write(transcription_from_filename(wav_path.stem))
        except FileExistsError:
            pass
        try:
            tokens = transcription_tokens(transcription.read_text(encoding="utf-8-sig"))
        except ValueError as error:
            raise click.ClickException(f"{transcription.name}: {error}") from error
        if not any(token != "SP" for token in tokens):
            raise click.ClickException(
                f"No kana in {transcription.name}. Edit the input .lab file."
            )
        graphemes.extend(tokens)

    print()
    print("Phase 1: Done.")
    print()
    print("Phase 2: Generating label files...")
    print()

    get_AP = LoudnessSpectralcentroidAPDetector()
    try:
        grapheme_to_phoneme = PyOpenJTalkG2P(graphemes)
    except ValueError as error:
        raise click.ClickException(str(error)) from error
    dataset = grapheme_to_phoneme.get_dataset(voicebank_wav_files)
    for wav_path, ph_seq, _, _ in dataset:
        if not any(phone != "SP" for phone in ph_seq):
            raise click.ClickException(
                f"No phonemes in {wav_path.with_suffix('.lab')}."
            )

    torch.set_grad_enabled(False)

    model = LitForcedAlignmentTask.load_from_checkpoint(
        SOURCE_DIR / "ckpt" / "step.100000.ckpt"
    )
    model.set_inference_mode("force")

    trainer = pl.Trainer(logger=False)

    predictions = trainer.predict(model, dataloaders=dataset, return_predictions=True)

    predictions = get_AP.process(predictions)
    predictions, log = post_processing(predictions)

    exporter = Exporter(predictions, log)
    exporter.export(["htk"])

    print()
    print("Phase 2: Done.")
    if format_ == "labels":
        return
    print()
    print("Phase 3: Generating oto.ini file...")
    print()

    recordings: list[tuple[str, list[Phrase]]] = []
    for (
        wav_path,
        duration,
        _,
        phone_seq,
        phone_times,
        word_seq,
        word_times,
    ) in predictions:
        try:
            if not isfinite(duration) or duration <= 0:
                raise ValueError("Invalid recording duration.")
            phrases = aligned_phrases(
                milliseconds(phone_seq, phone_times, duration),
                milliseconds(word_seq, word_times, duration),
                grapheme_to_phoneme.dictionary,
                duration * 1000,
            )
        except ValueError as error:
            click.echo(f"Skipping {wav_path.name}: {error}", err=True)
            continue
        recordings.append((wav_path.name, phrases))

    bpm = 120.0
    if recordings and format_ != "cv":
        estimate = estimate_bpm(phrases for _, phrases in recordings)
        if estimate is None:
            click.echo("Could not estimate recording BPM. Defaulting to 120.")
        bpm = click.prompt(
            "Recording BPM", value_proc=positive_bpm, default=str(estimate or 120)
        )

    otoini = utaupy.otoini.OtoIni()
    occurrences: Counter[str] = Counter()
    for filename, phrases in tqdm.tqdm(recordings):
        timings = list(generate_timings(phrases, format_, bpm))
        if not timings:
            click.echo(f"Skipping {filename}: no usable vowel intervals.", err=True)
        for timing in timings:
            alias = timing.alias
            occurrences[alias] += 1
            count = occurrences[alias]
            if limit is not None and count > limit:
                continue
            if limit is not None and count > 1:
                alias += str(count)
            oto = utaupy.otoini.Oto()
            entry = cast("OtoEntry", oto)
            entry.filename = filename
            entry.alias = alias + suffix
            entry.offset = timing.offset
            entry.preutterance = timing.preutterance
            entry.overlap = timing.overlap
            entry.consonant = timing.consonant
            entry.cutoff = timing.cutoff
            otoini.append(oto)

    if not otoini:
        raise click.ClickException("No usable oto.ini entries were generated.")
    try:
        # Encode before opening the output so unsupported aliases cannot truncate it.
        output = "".join(f"{oto}\r\n" for oto in otoini).encode("cp932")
    except UnicodeEncodeError as error:
        raise click.ClickException(
            f"oto.ini contains characters unsupported by CP932: {error}"
        ) from error
    (voicebank_dir / "oto-SOFAEstimation.ini").write_bytes(output)

    print()
    print("Phase 3: Done.")


if __name__ == "__main__":
    main()

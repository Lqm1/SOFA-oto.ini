import pathlib
import re
import sys
import tomllib
import warnings
from dataclasses import dataclass
from typing import Protocol, cast

import click
import lightning as pl
import torch
import tqdm
import utaupy

SOURCE_DIR = pathlib.Path(__file__).resolve().parent


@dataclass(frozen=True, slots=True)
class AlignedPhone:
    start: float
    end: float
    symbol: str


class OtoEntry(Protocol):
    """The fields accepted by utaupy's Oto serializer."""

    filename: str
    alias: str
    offset: float
    overlap: float
    preutterance: float
    consonant: float
    cutoff: float


def split_kana_combinations(s):
    pattern = r"([ぁ-んァ-ンヴー][ぁぃぅぇぉゃゅょっァィゥェォャュョッー]*)"
    return re.findall(pattern, s)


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
    voicebank_wav_files = list(voicebank_dir.glob("*.wav"))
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

    from g2p import PyOpenJTalkG2P

    generate_vcv_oto_ini_flag = input("Generate VCV oto.ini? (y/n): ") == "y"
    suffix = input("Enter the suffix to add to the after all entries in the oto.ini: ")
    duplicate_alias_numbering = input("Number the duplicate aliases? (y/n): ") == "y"
    if duplicate_alias_numbering:
        duplicate_alias_numbering_limit = int(
            input(
                "Enter the number of duplicate aliases to allow before numbering (Default 100): "
            )
            or "100"
        )
    else:
        duplicate_alias_numbering_limit = 0

    print()
    print("Phase 1: Preparing SOFA transcriptions...")
    print()

    graphemes = []
    for wav_path in tqdm.tqdm(voicebank_wav_files):
        transcription = wav_path.with_suffix(".lab")
        try:
            with transcription.open("x", encoding="utf-8") as file:
                file.write(" ".join(split_kana_combinations(wav_path.stem[1:])))
        except FileExistsError:
            pass
        graphemes.extend(transcription.read_text(encoding="utf-8").split())

    print()
    print("Phase 1: Done.")
    print()
    print("Phase 2: Generating label files...")
    print()

    get_AP = LoudnessSpectralcentroidAPDetector()
    grapheme_to_phoneme = PyOpenJTalkG2P(graphemes)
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
    print()
    print("Phase 3: Generating oto.ini file...")
    print()

    if generate_vcv_oto_ini_flag:
        otoini = utaupy.otoini.OtoIni()
        with tqdm.tqdm(total=len(predictions)) as pbar:
            for wav_path, _, _, _, _, word_seq, _ in predictions:
                label = utaupy.label.load(
                    str(
                        wav_path.parent
                        / "htk"
                        / "phones"
                        / wav_path.with_suffix(".lab").name
                    ),
                    encoding="utf-8",
                )
                phonemes: list[AlignedPhone] = []
                for phoneme in label:
                    start, end, symbol = phoneme.start, phoneme.end, phoneme.symbol
                    if start is None or end is None or symbol is None:
                        raise click.ClickException(
                            f"Incomplete phone label for {wav_path}."
                        )
                    if symbol not in {"SP", "AP"}:
                        phonemes.append(AlignedPhone(start, end, symbol))
                aligned_graphemes = []
                index = 0
                previous_phone = None
                for grapheme in word_seq:
                    if grapheme == "BND":
                        previous_phone = None
                    if grapheme in {"SP", "AP", "BND"}:
                        continue
                    phones = grapheme_to_phoneme.dictionary[grapheme]
                    group = phonemes[index : index + len(phones)]
                    if [phone.symbol for phone in group] != phones:
                        break
                    aligned_graphemes.append((grapheme, group, previous_phone))
                    previous_phone = group[-1]
                    index += len(phones)
                if index != len(phonemes) or len(aligned_graphemes) != sum(
                    word not in {"SP", "AP", "BND"} for word in word_seq
                ):
                    warnings.warn(f"Word and phone labels do not match for {wav_path}.")
                    pbar.update(1)
                    continue
                htk_to_ms = 1e-4
                aliases: list[str] = []
                for grapheme, phones, previous_phone in aligned_graphemes:
                    first_phone = phones[0]
                    anchor_phone = phones[1] if len(phones) > 1 else first_phone
                    last_phone = phones[-1]

                    alias_prefix = (
                        "-" if previous_phone is None else previous_phone.symbol.lower()
                    )
                    alias = f"{alias_prefix} {grapheme}"
                    alias_count = aliases.count(alias)
                    if (
                        duplicate_alias_numbering
                        and 0 < alias_count < duplicate_alias_numbering_limit
                    ):
                        alias += str(alias_count + 1)
                    aliases.append(alias)

                    offset = first_phone.start * htk_to_ms
                    if previous_phone is not None:
                        previous_duration = previous_phone.end - previous_phone.start
                        offset = (
                            first_phone.start - previous_duration * 0.2
                        ) * htk_to_ms
                    anchor = anchor_phone.start * htk_to_ms - offset
                    usable_length = (last_phone.end * htk_to_ms - offset) * 0.8

                    oto = utaupy.otoini.Oto()
                    # utaupy initializes these fields with integer zeros and serializes floats.
                    entry = cast("OtoEntry", oto)
                    entry.filename = wav_path.stem + ".wav"
                    entry.alias = alias + suffix
                    entry.offset = offset
                    entry.overlap = anchor / 3 if previous_phone is not None else 0.0
                    entry.preutterance = (
                        0.0 if previous_phone is None and len(phones) == 1 else anchor
                    )
                    entry.consonant = anchor + (usable_length - anchor) * 0.2
                    entry.cutoff = -usable_length
                    otoini.append(oto)
                pbar.update(1)
        otoini.write(str(voicebank_dir / "oto-SOFAEstimation.ini"))

    print()
    print("Phase 3: Done.")


if __name__ == "__main__":
    main()

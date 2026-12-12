import sys
import pathlib

sys.path.append(str(pathlib.Path(__file__).resolve().parent / "SOFA"))
import tqdm
import re
import tomllib
import click
from g2p import PyOpenJTalkG2P
import warnings
from modules.AP_detector import LoudnessSpectralcentroidAPDetector
from modules.utils.post_processing import post_processing
from modules.utils.export_tool import Exporter
import torch
from train import LitForcedAlignmentTask
import lightning as pl
import utaupy


def split_kana_combinations(s):
    pattern = r"([ぁ-んァ-ンヴー][ぁぃぅぇぉゃゅょっァィゥェォャュョッー]*)"
    return re.findall(pattern, s)


with open("pyproject.toml", "rb") as f:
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
        print("No wav files found in the specified folder.")
        input("Press Enter to exit.")
        return
    generate_vcv_oto_ini_flag = input("Generate VCV oto.ini? (y/n): ") == "y"
    generate_cvvc_oto_ini_flag = input("Generate CVVC oto.ini? (y/n): ") == "y"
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
            raise click.ClickException(f"No phonemes in {wav_path.with_suffix('.lab')}.")

    torch.set_grad_enabled(False)

    model = LitForcedAlignmentTask.load_from_checkpoint("src/ckpt/step.100000.ckpt")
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
                phonemes: list[utaupy.label.Phoneme] = [
                    phoneme for phoneme in label if phoneme.symbol not in ["SP", "AP"]
                ]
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
                time_order_ratio = 10 ** (-4)
                aliases = []
                for grapheme, phoneme_like_grapheme, previous_phone in aligned_graphemes:
                    if len(phoneme_like_grapheme) == 1:
                        alias = (
                            f"- {grapheme}"
                            if previous_phone is None
                            else f"{previous_phone.symbol.lower()} {grapheme}"
                        )
                        if alias in aliases:
                            if duplicate_alias_numbering:
                                if (
                                    not aliases.count(alias) + 1
                                    > duplicate_alias_numbering_limit
                                ):
                                    alias += str(aliases.count(alias) + 1)
                        aliases.append(alias)
                        if suffix:
                            alias += suffix
                        oto = utaupy.otoini.Oto()
                        oto.filename = wav_path.stem + ".wav"
                        oto.alias = alias
                        oto.offset = (
                            phoneme_like_grapheme[0].start * time_order_ratio
                            if previous_phone is None
                            else (
                                phoneme_like_grapheme[0].start
                                - (
                                    previous_phone.end
                                    - previous_phone.start
                                )
                                * 0.2
                            )
                            * time_order_ratio
                        )
                        oto.overlap = (
                            0.0
                            if previous_phone is None
                            else (
                                phoneme_like_grapheme[0].start * time_order_ratio
                                - oto.offset
                            )
                            / 3
                        )
                        oto.preutterance = (
                            0.0
                            if previous_phone is None
                            else phoneme_like_grapheme[0].start * time_order_ratio
                            - oto.offset
                        )
                        oto.consonant = (
                            phoneme_like_grapheme[0].start * time_order_ratio
                            - oto.offset
                        ) + (
                            (
                                (
                                    (
                                        phoneme_like_grapheme[0].end * time_order_ratio
                                        - oto.offset
                                    )
                                    * 0.8
                                )
                                - (
                                    phoneme_like_grapheme[0].start * time_order_ratio
                                    - oto.offset
                                )
                            )
                            * 0.2
                        )
                        oto.cutoff = (
                            -(
                                phoneme_like_grapheme[0].end * time_order_ratio
                                - oto.offset
                            )
                            * 0.8
                        )
                    elif len(phoneme_like_grapheme) == 2:
                        alias = (
                            f"- {grapheme}"
                            if previous_phone is None
                            else f"{previous_phone.symbol.lower()} {grapheme}"
                        )
                        if alias in aliases:
                            if duplicate_alias_numbering:
                                if (
                                    not aliases.count(alias) + 1
                                    > duplicate_alias_numbering_limit
                                ):
                                    alias += str(aliases.count(alias) + 1)
                        aliases.append(alias)
                        if suffix:
                            alias += suffix
                        oto = utaupy.otoini.Oto()
                        oto.filename = wav_path.stem + ".wav"
                        oto.alias = alias
                        oto.offset = (
                            phoneme_like_grapheme[0].start * time_order_ratio
                            if previous_phone is None
                            else (
                                phoneme_like_grapheme[0].start
                                - (
                                    previous_phone.end
                                    - previous_phone.start
                                )
                                * 0.2
                            )
                            * time_order_ratio
                        )
                        oto.overlap = (
                            0.0
                            if previous_phone is None
                            else (
                                phoneme_like_grapheme[1].start * time_order_ratio
                                - oto.offset
                            )
                            / 3
                        )
                        oto.preutterance = (
                            phoneme_like_grapheme[1].start * time_order_ratio
                            - oto.offset
                        )
                        oto.consonant = (
                            phoneme_like_grapheme[1].start * time_order_ratio
                            - oto.offset
                        ) + (
                            (
                                (
                                    (
                                        phoneme_like_grapheme[1].end * time_order_ratio
                                        - oto.offset
                                    )
                                    * 0.8
                                )
                                - (
                                    phoneme_like_grapheme[1].start * time_order_ratio
                                    - oto.offset
                                )
                            )
                            * 0.2
                        )
                        oto.cutoff = (
                            -(
                                phoneme_like_grapheme[1].end * time_order_ratio
                                - oto.offset
                            )
                            * 0.8
                        )
                    else:
                        alias = (
                            f"- {grapheme}"
                            if previous_phone is None
                            else f"{previous_phone.symbol.lower()} {grapheme}"
                        )
                        if alias in aliases:
                            if duplicate_alias_numbering:
                                if (
                                    not aliases.count(alias) + 1
                                    > duplicate_alias_numbering_limit
                                ):
                                    alias += str(aliases.count(alias) + 1)
                        aliases.append(alias)
                        if suffix:
                            alias += suffix
                        oto = utaupy.otoini.Oto()
                        oto.filename = wav_path.stem + ".wav"
                        oto.alias = alias
                        oto.offset = (
                            phoneme_like_grapheme[0].start * time_order_ratio
                            if previous_phone is None
                            else (
                                phoneme_like_grapheme[0].start
                                - (
                                    previous_phone.end
                                    - previous_phone.start
                                )
                                * 0.2
                            )
                            * time_order_ratio
                        )
                        oto.overlap = (
                            0.0
                            if previous_phone is None
                            else (
                                phoneme_like_grapheme[1].start * time_order_ratio
                                - oto.offset
                            )
                            / 3
                        )
                        oto.preutterance = (
                            phoneme_like_grapheme[1].start * time_order_ratio
                            - oto.offset
                        )
                        oto.consonant = (
                            phoneme_like_grapheme[1].start * time_order_ratio
                            - oto.offset
                        ) + (
                            (
                                (
                                    (
                                        phoneme_like_grapheme[-1].end * time_order_ratio
                                        - oto.offset
                                    )
                                    * 0.8
                                )
                                - (
                                    phoneme_like_grapheme[1].start * time_order_ratio
                                    - oto.offset
                                )
                            )
                            * 0.2
                        )
                        oto.cutoff = (
                            -(
                                phoneme_like_grapheme[-1].end * time_order_ratio
                                - oto.offset
                            )
                            * 0.8
                        )
                    otoini.append(oto)
                pbar.update(1)
        otoini.write(str(voicebank_dir / "oto-SOFAEstimation.ini"))

    # TODO: Generate CVVC oto.ini from .lab
    if generate_cvvc_oto_ini_flag:
        print("CVVC oto.ini generation is not supported yet.")
        input("Press Enter to exit.")

    print()
    print("Phase 3: Done.")
    print()
    input("Press Enter to exit.")


if __name__ == "__main__":
    main()

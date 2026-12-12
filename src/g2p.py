import re
import unicodedata
from collections.abc import Iterable
from functools import lru_cache

import pyopenjtalk
from modules.g2p import DictionaryG2P

KANA_MORA = re.compile(r"[ぁ-ゖァ-ヶ][ぁぃぅぇぉゃゅょゎァィゥェォャュョヮ]*|ー")
HIRAGANA_TO_KATAKANA = str.maketrans(
    {chr(c): chr(c + 0x60) for c in range(0x3041, 0x3097)}
)
LONG_VOWEL_KANA = dict(zip("aiueo", "あいうえお", strict=True))


def transcription_from_filename(stem: str) -> str:
    chunks = re.split(r"[_\s]+", unicodedata.normalize("NFKC", stem))
    return " SP ".join(
        " ".join(morae) for chunk in chunks if (morae := KANA_MORA.findall(chunk))
    )


@lru_cache(maxsize=1024)
def pronunciation(grapheme: str) -> tuple[str, ...]:
    # Katakana keeps isolated は and へ from being read as particles.
    phones = pyopenjtalk.g2p(grapheme.translate(HIRAGANA_TO_KATAKANA), join=False)
    return tuple(phones) if isinstance(phones, list) else ()


def transcription_tokens(transcription: str) -> list[str]:
    tokens: list[str] = []
    for word in unicodedata.normalize(
        "NFKC", transcription.removeprefix("\ufeff")
    ).split():
        for token in re.findall(r"[^ーっッ]+|[ーっッ]", word):
            if token == "ー":
                phones = (
                    pronunciation(tokens[-1]) if tokens and tokens[-1] != "SP" else ()
                )
                if not phones or phones[-1] not in LONG_VOWEL_KANA:
                    raise ValueError("A long vowel mark must follow a vowel.")
                token = LONG_VOWEL_KANA[phones[-1]]
            tokens.append(token)
    return tokens


class PyOpenJTalkG2P(DictionaryG2P):
    def __init__(self, graphemes: Iterable[str]):
        self.set_in_format("lab")
        self.dictionary = {}
        for grapheme in dict.fromkeys(graphemes):
            if grapheme == "SP":
                continue
            phones = pronunciation(grapheme)
            if not phones or phones[0] == "SP" or phones[-1] == "SP":
                raise ValueError(f"No usable pronunciation for {grapheme}.")
            self.dictionary[grapheme] = list(phones)

    def __call__(self, text: str):
        return super().__call__(" ".join(transcription_tokens(text)))

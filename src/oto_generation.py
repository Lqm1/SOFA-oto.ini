"""Convert SOFA's Japanese phone alignments into UTAU timing suggestions."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from math import isfinite
from statistics import median
from typing import Literal

VoicebankFormat = Literal["cv", "cvvc", "vcv"]
VOWELS = frozenset("aiueoAIUEON")
PAUSES = frozenset({"SP", "AP", "BND"})


@dataclass(frozen=True, slots=True)
class Interval:
    """An alignment interval in milliseconds."""

    symbol: str
    start: float
    end: float


@dataclass(frozen=True, slots=True)
class Mora:
    kana: str
    first: Interval
    vowel: Interval


@dataclass(frozen=True, slots=True)
class Phrase:
    morae: list[Mora]
    release_limit: float


@dataclass(frozen=True, slots=True)
class Timing:
    alias: str
    offset: float
    preutterance: float
    overlap: float
    consonant: float
    cutoff: float


def milliseconds(
    symbols: Iterable[str], intervals: Iterable[tuple[float, float]], duration: float
) -> list[Interval]:
    result = []
    for symbol, (start, end) in zip(symbols, intervals, strict=True):
        if not isfinite(start) or not isfinite(end) or end < start:
            raise ValueError(f"Invalid alignment interval for {symbol}.")
        result.append(
            Interval(
                symbol,
                max(0.0, min(start, duration)) * 1000,
                max(0.0, min(end, duration)) * 1000,
            )
        )
    return result


def aligned_phrases(
    phones: Sequence[Interval],
    words: Sequence[Interval],
    dictionary: Mapping[str, Sequence[str]],
    duration_ms: float,
) -> list[Phrase]:
    """Group SOFA phones by the same dictionary used during inference."""
    speech = [phone for phone in phones if phone.symbol not in PAUSES]
    phrases: list[Phrase] = []
    morae: list[Mora] = []
    closure: Interval | None = None
    index = 0

    def finish(limit: float) -> None:
        nonlocal morae, closure
        if morae:
            if closure is not None:
                limit = min(limit, closure.start)
            phrases.append(Phrase(morae, min(limit, duration_ms)))
            morae = []
        closure = None

    for word in words:
        if word.symbol in PAUSES:
            finish(word.start if word.symbol == "AP" else word.end)
            continue
        expected = dictionary.get(word.symbol, ())
        group = speech[index : index + len(expected)]
        if not group or [phone.symbol for phone in group] != list(expected):
            raise ValueError(f"Word and phone labels disagree at {word.symbol}.")
        index += len(group)
        first, last = group[0], group[-1]
        preceding = (
            closure if closure is not None else (morae[-1].vowel if morae else None)
        )
        if preceding is not None and first.start - preceding.end > 0.001:
            # A pause can also appear only in SOFA's phone tier.
            finish(first.start)
        if last.symbol in VOWELS:
            if closure is not None:
                if first.symbol in VOWELS:
                    finish(first.start)
                else:
                    # Give the geminate its closure without inventing a separate っ sample.
                    first = Interval(first.symbol, closure.start, first.end)
                    closure = None
            morae.append(Mora(word.symbol.replace("ゔ", "ヴ"), first, last))
        elif len(group) == 1 and last.symbol == "cl":
            closure = Interval(
                "cl", closure.start if closure else first.start, last.end
            )
        else:
            finish(first.start)

    if index != len(speech):
        raise ValueError("The alignment has phones left over after its final word.")
    finish(duration_ms)
    return phrases


def estimate_bpm(recordings: Iterable[Sequence[Phrase]]) -> int | None:
    """Use widely spaced vowel onsets and check agreement across recordings."""
    beats = []
    for phrases in recordings:
        slopes = []
        for phrase in phrases:
            for index, mora in enumerate(phrase.morae):
                for distance in range(3, min(index, 6) + 1):
                    earlier = phrase.morae[index - distance].vowel
                    if earlier.symbol.lower() != mora.vowel.symbol.lower():
                        slopes.append((mora.vowel.start - earlier.start) / distance)
        if len(slopes) >= 3:
            beats.append(median(slopes))
    if not beats:
        return None
    beat = median(beats)
    if (
        beat <= 0
        or sum(abs(value - beat) < beat * 0.04 for value in beats) < len(beats) * 0.75
    ):
        return None
    return round(12_000 / beat) * 5 or None


def _timing(
    alias: str,
    offset: float,
    anchor: float,
    end: float,
    overlap: float,
    fixed_tail: float,
) -> Timing | None:
    if end - anchor <= 1.0:
        return None
    return Timing(
        alias,
        offset,
        anchor - offset,
        overlap,
        min(anchor + fixed_tail, end - 1.0) - offset,
        offset - end,
    )


def _syllable(
    alias: str,
    mora: Mora,
    previous: Interval | None,
    beat: float,
) -> Timing | None:
    anchor = mora.vowel.start
    if previous is None:
        offset, overlap, end, fixed_tail = mora.first.start, 0.0, mora.vowel.end, 100.0
    else:
        # Keep the whole onset and keep the crossfade in the preceding vowel.
        offset = max(previous.start, min(mora.first.start, anchor - beat / 2))
        overlap = min(beat / 6, max(0.0, mora.first.start - offset))
        end = min(mora.vowel.end, anchor + beat * (2 / 3))
        fixed_tail = beat / 4
    # Leave a stretchable vowel even when the aligned vowel is short.
    return _timing(
        alias, offset, anchor, end, overlap, min(fixed_tail, (end - anchor) / 2)
    )


def _transition(mora: Mora, previous: Interval, beat: float) -> Timing | None:
    prefix = previous.symbol.lower()
    first = mora.first
    if first.symbol in VOWELS and first.symbol != "N":
        return _syllable(f"{prefix} {mora.kana}", mora, previous, beat)

    offset = max(previous.start, first.start - 100.0)
    end = mora.vowel.end if first.symbol == "N" else mora.vowel.start
    return _timing(
        f"{prefix} {first.symbol.lower()}",
        offset,
        first.start,
        end,
        (first.start - offset) / 3,
        10.0,
    )


def generate_timings(
    phrases: Sequence[Phrase],
    format_: VoicebankFormat,
    bpm: float,
) -> Iterable[Timing]:
    beat = 60_000 / bpm
    for phrase in phrases:
        previous = None
        for mora in phrase.morae:
            alias = mora.kana
            if format_ == "vcv":
                prefix = previous.symbol.lower() if previous else "-"
                alias = f"{prefix} {alias}"
            timing = _syllable(
                alias, mora, previous if format_ == "vcv" else None, beat
            )
            if timing is not None:
                yield timing
            if format_ == "cvvc" and previous is not None:
                transition = _transition(mora, previous, beat)
                if transition is not None:
                    yield transition
            previous = mora.vowel

        if previous is None or format_ == "cv":
            continue
        preutterance = beat / 2 if format_ == "vcv" else 100.0
        offset = max(previous.start, previous.end - preutterance)
        release_length = beat * (7 / 6) if format_ == "vcv" else 200.0
        release = _timing(
            f"{previous.symbol.lower()} R",
            offset,
            previous.end,
            min(phrase.release_limit, offset + release_length),
            min((previous.end - offset) / 3, beat / 6),
            beat / 4 if format_ == "vcv" else 20.0,
        )
        if release is not None:
            yield release

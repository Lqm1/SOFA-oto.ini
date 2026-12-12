# SOFA Oto.ini

[![Python Version](https://img.shields.io/badge/python-3.14-blue.svg)](https://docs.python.org/3.14/)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](https://www.gnu.org/licenses/gpl-3.0)

**SOFA Oto.ini** is a tool that automates the generation of `oto.ini` files by extracting graphemes from UTAU voicebanks, performing g2p conversion using PyOpenJTalk, and estimating labels with the SOFA module.

[日本語READMEはこちら](README.md)

## Table of Contents

- [Overview](#overview)
- [Features](#features)
- [Directory Structure](#directory-structure)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Usage](#usage)
- [Notes](#notes)
- [Contributing](#contributing)
- [License](#license)
- [Contact](#contact)

## Overview

SOFA Oto.ini extracts graphemes (kana) from UTAU voicebank filenames and performs g2p conversion using **PyOpenJTalk**. Then, the **SOFA** module estimates labels, ultimately generating an `oto.ini` file (e.g., `oto-SOFAEstimation.ini`). Note that PyOpenJTalk is only responsible for g2p conversion, while SOFA handles label estimation.

## Features

- **Grapheme Extraction:**
  Extracts graphemes from voice file names and generates SOFA input `.lab` files.

- **g2p Conversion (PyOpenJTalk):**
  Generates phoneme sequences from the extracted text using PyOpenJTalk.
  ※ PyOpenJTalk is used only for g2p conversion.

- **Label Estimation (SOFA):**
  SOFA estimates labels based on the phoneme sequences obtained from PyOpenJTalk and other information.

- **oto.ini Generation:**
  Generates Japanese CV, CVVC, and VCV configurations from the estimated phoneme boundaries.

## Directory Structure

```
Directory structure:
└── SOFA-oto.ini/
    ├── README.md
    ├── README_EN.md
    ├── LICENSE
    ├── pyproject.toml
    ├── uv.lock
    └── src/
        ├── g2p.py
        ├── main.py
        ├── oto_generation.py
        ├── SOFA/
        ├── sofa-runtime/
        │   └── pyproject.toml
        └── ckpt/
            └── .gitkeep
```

## Prerequisites

- **OS** Windows x64
- **uv** Required. uv manages Python 3.14 and the virtual environment. [uv installation guide](https://docs.astral.sh/uv/getting-started/installation/)
- **Git** Used to clone the repository and its SOFA submodule.
- **FFmpeg** Extract a [Windows shared build](https://www.gyan.dev/ffmpeg/builds/#release-builds) and add its `bin` directory containing `avcodec-*.dll` to `PATH`. TorchCodec uses it to read WAV files.

## Installation

If you need to install uv, run this command in PowerShell.

```powershell
winget install --id astral-sh.uv --exact
```

1. Clone the repository and its submodule.

   ```powershell
   git clone --recurse-submodules https://github.com/Lqm1/SOFA-oto.ini
   cd SOFA-oto.ini
   ```

2. Install the dependencies pinned by [uv.lock](uv.lock).

   ```powershell
   uv sync --locked --no-dev
   ```

3. Place a trained checkpoint that supports Japanese phonemes at `src/ckpt/step.100000.ckpt`.

## Usage

From the repository root, pass the path to the UTAU voicebank directory to `uv run`.

```powershell
uv run --locked --no-dev src/main.py "path to voicebank directory"
```

During execution, the following phases will be processed:

- **Phase 1:**
  Generates a kana transcription from the WAV filename when there is no matching `.lab` file.

- **Phase 2:**
  Passes the `.lab` files and a PyOpenJTalk pronunciation dictionary to SOFA's Dictionary G2P, then writes the estimated HTK labels to `htk/phones` and `htk/words`.

- **Phase 3:**
  Writes `oto-SOFAEstimation.ini` in CP932 (Windows Shift_JIS). Review the generated settings before saving them as `oto.ini`.

Select `cv`, `cvvc`, or `vcv` (the default). You can also specify an alias suffix and enable duplicate numbering. When enabled, numbering applies across the whole folder and is added before the suffix, as in `か_A4` and `か2_A4`. The limit sets the maximum number of entries per alias.

| Format | Example aliases | Preutterance anchor |
| --- | --- | --- |
| CV | `か` | Vowel onset |
| CVVC | `か`, `a k`, `a い`, `i R` | Vowel onset for CV and VV, consonant onset for VC, vowel end for releases |
| VCV | `- あ`, `a か`, `a R` | Vowel onset, or vowel end for releases |

For CVVC and VCV, press Enter to accept the estimated recording BPM or enter the original recording BPM. The fallback is 120 BPM.
Select `labels` to generate only HTK labels.

## Notes

- **Input Files:**
  Include the pronunciation in the WAV filename using kana, for example `か.wav` or `_あかさたな.wav`. Underscores or spaces between kana groups mark phrase breaks.

- **Input .lab files:**
  To specify the kana to align, edit the `.lab` file alongside the WAV of the same name. Use one UTF-8 line with kana separated by single spaces. Mark a phrase boundary with `SP`, as in `きゃ SP あ`. Silence and breaths detected by SOFA also break phrases. In VCV, the next alias starts a new phrase, for example `- あ`. The input `.lab` is reused on subsequent runs.

## Contributing

Bug reports, feature requests, and pull requests are welcome. Please use [Issues](https://github.com/Lqm1/SOFA-oto.ini/issues) for discussions.

From the repository root, install the development dependencies and run Ruff's lint and format checks and ty's type checks.

```powershell
uv sync --locked
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked ty check
uv run --locked -m unittest discover -s tests
```

Run `uv run --locked ruff format` to apply formatting. The checks cover this repository's code.

For VS Code, run `uv sync --locked`, open the repository root, and install the recommended Python, Ruff, and ty extensions. Ruff formats Python files on save, and ty checks their types. If a different interpreter is already selected, use `Python: Select Interpreter` to select `.venv`.

Declare the app's direct dependencies in [pyproject.toml](pyproject.toml) and SOFA's inference dependencies in [src/sofa-runtime/pyproject.toml](src/sofa-runtime/pyproject.toml). To refresh the dependency resolution, run `uv lock --upgrade`, then verify the result with `uv sync --locked`.

## License

This project is licensed under the [GPL-3.0 License](https://www.gnu.org/licenses/gpl-3.0).

## Contact

For inquiries or suggestions, feel free to contact [info@lami.zip](mailto:info@lami.zip).


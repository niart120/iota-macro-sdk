"""Regenerate the private wire models. Run with uv run scripts/generate_models.py."""

import argparse
import hashlib
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote

import httpx

TARGET = Path(__file__).resolve().parents[1] / "src/iota_macro/_iota/_generated.py"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ref", help="Project_Iota tag or commit")
    ref = parser.parse_args().ref
    url = "https://niart120.github.io/Project_Iota/openapi.json"
    if ref:
        url = f"https://raw.githubusercontent.com/niart120/Project_Iota/{quote(ref, safe='')}/docs/openapi.json"
    data = httpx.get(url, timeout=30, follow_redirects=True).raise_for_status().content
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "openapi.json"
        source.write_bytes(data)
        output = source.with_suffix(".py")
        subprocess.run(
            [
                "datamodel-codegen",
                "--input",
                str(source),
                "--input-file-type",
                "openapi",
                "--output",
                str(output),
                "--output-model-type",
                "pydantic_v2.BaseModel",
                "--target-python-version",
                "3.12",
                "--disable-timestamp",
                "--enum-field-as-literal",
                "all",
                "--formatters",
                "black",
                "isort",
                "--use-annotated",
            ],
            check=True,
        )
        header = f"# Source: {url}\n# SHA256: {hashlib.sha256(data).hexdigest()}\n"
        TARGET.write_text(
            header + output.read_text(encoding="utf-8"), encoding="utf-8", newline="\n"
        )


if __name__ == "__main__":
    main()

import argparse
import csv
import gzip
import hashlib
import io
from pathlib import Path

DROP_FIRST, DROP_LAST = 90_001, 100_000  # data rows removed (DDR-G0)
API_SAMPLE_ROWS = 100_000


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def prepare_core(src: Path, out_dir: Path) -> None:
    if not src.is_file():
        raise FileNotFoundError(f"Source file not found: {src}")

    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "paysim_core.csv"
    row_num = 0
    written = 0

    with src.open("rb") as fin, out.open("wb") as fout:
        header = fin.readline()
        if not header:
            raise ValueError("Source CSV is empty.")
        fout.write(b"core_row_num," + header)

        for row_num, line in enumerate(fin, start=1):  # 1-based data row
            if DROP_FIRST <= row_num <= DROP_LAST:
                continue
            fout.write(str(row_num).encode("ascii") + b"," + line)
            written += 1

    print(f"data rows read: {row_num:,}  written: {written:,}")
    print(f"sha256 source: {sha256(src)}")
    print(f"sha256 output: {sha256(out)}")


def prepare_api(src: Path, out: Path) -> None:
    if not src.is_file():
        raise FileNotFoundError(
            f"Raw PaySim dataset not found at {src}. "
            "Place it outside the repository and pass --src."
        )

    out.parent.mkdir(parents=True, exist_ok=True)
    print(f"Reading first {API_SAMPLE_ROWS:,} rows from {src}...")

    rows = []
    with src.open(mode="r", encoding="utf-8", newline="") as f_in:
        reader = csv.reader(f_in)
        header = next(reader)
        rows.append(header)

        for i, row in enumerate(reader):
            if i >= API_SAMPLE_ROWS:
                break
            rows.append(row)

    print(f"Writing deterministic gzipped sample to {out}...")
    with (
        out.open("wb") as raw_out,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw_out, mtime=0) as gz_file,
        io.TextIOWrapper(gz_file, encoding="utf-8", newline="") as f_out,
    ):
        writer = csv.writer(f_out)
        writer.writerows(rows)

    print(f"Successfully generated {out}!")
    print(f"sha256 output: {sha256(out)}")


def main() -> None:
    p = argparse.ArgumentParser(description="Prepare raw data sources for landing.")
    sub = p.add_subparsers(dest="source", required=True)

    # Core subcommand (S0-05)
    core = sub.add_parser("core", help="PaySim -> paysim_core.csv")
    core.add_argument("--src", type=Path, required=True, help="Path to raw PaySim CSV")
    core.add_argument("--out", type=Path, required=True, help="Output directory")

    # API subcommand (SA-06)
    api = sub.add_parser("api", help="PaySim -> paysim_api_v1.csv.gz")
    api.add_argument("--src", type=Path, required=True, help="Path to raw PaySim CSV")
    api.add_argument(
        "--out",
        type=Path,
        default=Path("api/data/paysim_api_v1.csv.gz"),
        help="Output .csv.gz file path (default: api/data/paysim_api_v1.csv.gz)",
    )

    args = p.parse_args()

    if args.source == "core":
        prepare_core(args.src, args.out)
    elif args.source == "api":
        prepare_api(args.src, args.out)


if __name__ == "__main__":
    main()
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


def prepare_hmda(srcs: list[Path], year: int, out_dir: Path) -> None:
    files = []
    for src in srcs:
        with src.open("rb") as f:
            header, first = f.readline(), f.readline()
        row = dict(zip(next(csv.reader([header.decode()])),
                       next(csv.reader([first.decode()]))))
        if row["activity_year"] != str(year):
            raise SystemExit(f"{src.name}: activity_year is {row['activity_year']}, not {year}")
        files.append((row["state_code"], src, header))
    files.sort()  # alphabetical state order (DDR-G0)
    if not 3 <= len(files) <= 5:
        raise SystemExit("DDR-G0 needs 3-5 states")
    if len({h.rstrip(b"\r\n") for _, _, h in files}) != 1:
        raise SystemExit("the files have different headers")
    out_dir.mkdir(parents=True, exist_ok=True)
    eol = b"\r\n" if files[0][2].endswith(b"\r\n") else b"\n"
    out = out_dir / f"hmda_{year}.csv"
    row_num = 0
    with out.open("wb") as fout:
        fout.write(b"hmda_row_num," + files[0][2])     # one header
        for state, src, _ in files:
            before = row_num
            with src.open("rb") as fin:
                fin.readline()                          # skip this file's header
                for line in fin:
                    if not line.strip():
                        continue                        # ignore blank trailing lines
                    if not line.endswith(b"\n"):
                        line += eol                     # last line may lack a newline
                    row_num += 1
                    fout.write(str(row_num).encode("ascii") + b"," + line)
            print(f"{state}: {row_num - before:,} rows  sha256 {sha256(src)}")
    print(f"total rows: {row_num:,}")
    if not 50_000 <= row_num <= 1_000_000:
        print("WARNING: total is outside 50,000-1,000,000; pick other states")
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

    # HMDA subcommand (S0-06)
    hmda = sub.add_parser("hmda", help="HMDA state files -> hmda_<year>.csv")
    hmda.add_argument("--year", type=int, required=True)
    hmda.add_argument("--src", type=Path, nargs="+", required=True)
    hmda.add_argument("--out", type=Path, required=True)

    args = p.parse_args()

    if args.source == "core":
        prepare_core(args.src, args.out)
    elif args.source == "api":
        prepare_api(args.src, args.out)
    elif args.source == "hmda":
        prepare_hmda(args.src, args.year, args.out)


if __name__ == "__main__":
    main()
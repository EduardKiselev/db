#!/usr/bin/env python3
"""Генератор валидных PDF с текстом lorem ipsum без сторонних зависимостей.

  python3 scripts/gen_pdf.py --out contract.pdf --pages 3
  python3 scripts/gen_pdf.py --out big.pdf --size-mb 50

contract.pdf получается обычным многопстраничным документом.
big.pdf наполняется тем же lorem ipsum до заданного размера (padding-поток
не подключён к страницам, поэтому pdftotext читает только короткий текст,
а размер файла соответствует условию «~50 МБ»).
"""
import argparse
import random

LOREM = (
    "lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod tempor "
    "incididunt ut labore et dolore magna aliqua ut enim ad minim veniam quis nostrud "
    "exercitation ullamco laboris nisi ut aliquip ex ea commodo consequat duis aute "
    "irure dolor in reprehenderit in voluptate velit esse cillum dolore eu fugiat nulla "
    "pariatur excepteur sint occaecat cupidatat non proident sunt in culpa qui officia "
    "deserunt mollit anim id est laborum"
)


def esc(text):
    return text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def lorem_line(rng, width=96):
    out = []
    while len(" ".join(out)) < width:
        out.append(rng.choice(LOREM.split()))
    return " ".join(out)


def page_content(lines, title=None):
    out = ["BT", "/F1 10 Tf", "40 800 Td", "13 TL"]
    if title:
        out += ["/F2 16 Tf", f"({esc(title)}) Tj", "/F1 10 Tf", "T*"]
    for line in lines:
        out.append(f"({esc(line)}) Tj T*")
    out.append("ET")
    return "\n".join(out).encode("latin-1", "replace")


def build_pdf(pages_lines, titles, padding_lorem_bytes=0):
    """Собирает PDF 1.4 с корректной таблицей xref."""
    objs = {}
    n = len(pages_lines)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objs[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[2] = f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode()
    objs[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    for i, lines in enumerate(pages_lines):
        content = page_content(lines, titles[i] if titles else None)
        objs[4 + 2 * i] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 3 0 R /F2 3 0 R >> >> "
            f"/Contents {5 + 2 * i} 0 R >>"
        ).encode()
        objs[5 + 2 * i] = (b"<< /Length %d >>\nstream\n" % len(content)
                           + content + b"\nendstream")
    if padding_lorem_bytes:
        num = max(objs) + 1
        chunk = (LOREM + " ") * 64
        body = (chunk * (padding_lorem_bytes // len(chunk) + 1))[:padding_lorem_bytes]
        objs[num] = (b"<< /Length %d >>\nstream\n" % len(body)
                     + body.encode("latin-1") + b"\nendstream")

    buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = {}
    for num in sorted(objs):
        offsets[num] = len(buf)
        buf += f"{num} 0 obj\n".encode() + objs[num] + b"\nendobj\n"
    size = max(objs) + 1
    xref_pos = len(buf)
    buf += f"xref\n0 {size}\n".encode()
    buf += b"0000000000 65535 f \n"
    for num in range(1, size):
        buf += (b"%010d 00000 n \n" % offsets.get(num, 0))
    buf += (f"trailer\n<< /Size {size} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n").encode()
    return bytes(buf)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--pages", type=int, default=3)
    ap.add_argument("--size-mb", type=float, default=0.0)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--title", default="Lorem ipsum")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    pages = [[lorem_line(rng) for _ in range(55)] for _ in range(args.pages)]
    titles = [f"{args.title} - page {i + 1}" for i in range(args.pages)]

    padding = 0
    if args.size_mb:
        target = int(args.size_mb * 1024 * 1024)
        base = len(build_pdf(pages, titles))
        padding = max(0, target - base - 4 * 1024)

    data = build_pdf(pages, titles, padding)
    with open(args.out, "wb") as f:
        f.write(data)
    print(f"{args.out}: {len(data)} байт ({len(data) / 1024 / 1024:.2f} МБ), "
          f"страниц {args.pages}, padding {padding} байт")


if __name__ == "__main__":
    main()
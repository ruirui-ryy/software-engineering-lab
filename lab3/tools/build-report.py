"""Build the concise portrait report from Markdown; render every page for QA."""

import html
import re
from pathlib import Path

from pdf2image import convert_from_path
from PIL import Image as PILImage
from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Image,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "report"
ASSETS = OUTPUT / "assets"
QA = OUTPUT / "qa"
ASSETS.mkdir(exist_ok=True)
QA.mkdir(exist_ok=True)
pdfmetrics.registerFont(TTFont("Song", "C:/Windows/Fonts/simsun.ttc", subfontIndex=0))
pdfmetrics.registerFont(TTFont("Hei", "C:/Windows/Fonts/simhei.ttf"))
pdfmetrics.registerFontFamily("Song", normal="Song", bold="Hei", italic="Song", boldItalic="Hei")
GREEN = colors.HexColor("#205d49")
styles = {
    "body": ParagraphStyle(
        "Body", fontName="Song", fontSize=10.5, leading=16, spaceAfter=8, wordWrap="CJK"
    ),
    "title": ParagraphStyle(
        "Title",
        fontName="Hei",
        fontSize=20,
        leading=29,
        spaceAfter=12,
        textColor=GREEN,
        wordWrap="CJK",
    ),
    "h2": ParagraphStyle(
        "H2",
        fontName="Hei",
        fontSize=15,
        leading=23,
        spaceAfter=12,
        textColor=GREEN,
        wordWrap="CJK",
        keepWithNext=True,
    ),
    "h3": ParagraphStyle(
        "H3",
        fontName="Hei",
        fontSize=11,
        leading=17,
        spaceBefore=3,
        spaceAfter=5,
        wordWrap="CJK",
        keepWithNext=True,
    ),
    "cell": ParagraphStyle("Cell", fontName="Song", fontSize=9.5, leading=14, wordWrap="CJK"),
    "caption": ParagraphStyle(
        "Caption",
        fontName="Song",
        fontSize=9,
        leading=13,
        spaceAfter=10,
        spaceBefore=4,
        alignment=1,
        wordWrap="CJK",
    ),
    "code": ParagraphStyle(
        "Code",
        fontName="Song",
        fontSize=10,
        leading=15,
        spaceAfter=3,
        leftIndent=10,
        wordWrap="CJK",
    ),
}
WIDTH = A4[0] - 84


def para(text, style="body"):
    return Paragraph(html.escape(text).replace("`", ""), styles[style])


def make_table(lines):
    data = []
    for line in lines:
        parts = [part.strip() for part in line.strip().strip("|").split("|")]
        if all(re.fullmatch(r"[-: ]+", part) for part in parts):
            continue
        data.append([para(part, "cell") for part in parts])
    widths = [WIDTH * 0.34, WIDTH * 0.66]
    table = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e9f0e5")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 0), (-1, -1), 0.35, colors.HexColor("#d4ddd3")),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return [table, Spacer(1, 10)]


def figure(caption, relative):
    source = (OUTPUT / relative).resolve()
    image = PILImage.open(source).convert("RGB")
    boxes = {
        "02-events.png": (280, 435, 1396, 860),
        "04-promoted.png": (280, 240, 1396, 555),
        "08-review.png": (280, 435, 1396, 900),
        "07-roster.png": (280, 110, 1396, 905),
        "11-checkin.png": (280, 263, 980, 780),
    }
    if source.name in boxes:
        image = image.crop(boxes[source.name])
    target = ASSETS / source.name
    image.save(target)
    max_width, max_height = (350, 340) if source.name == "08-implementation.png" else (WIDTH, 205)
    if source.name == "07-roster.png":
        max_height = 335
    if source.name == "11-checkin.png":
        max_width, max_height = 270, 200
    scale = min(max_width / image.width, max_height / image.height)
    flow = Image(str(target), width=image.width * scale, height=image.height * scale)
    flow.hAlign = "CENTER"
    return KeepTogether([flow, para(caption, "caption")])


def decorate(canvas, document):
    canvas.setStrokeColor(colors.HexColor("#cbd8ca"))
    canvas.line(42, 39, A4[0] - 42, 39)
    canvas.setFillColor(colors.HexColor("#637969"))
    canvas.setFont("Song", 8)
    canvas.drawString(42, 26, "实验三 · 活动票务与报名系统 · 张辰曦 241870077")
    canvas.drawRightString(A4[0] - 42, 26, str(document.page))


def main():
    lines = (OUTPUT / "实验报告.md").read_text(encoding="utf-8").splitlines()
    story, index, code = [], 0, False
    while index < len(lines):
        line = lines[index].strip()
        if not line:
            index += 1
            continue
        if line == "<!-- pagebreak -->":
            story.append(PageBreak())
        elif line.startswith("```"):
            code = not code
        elif code:
            story.append(para(line, "code"))
        elif line.startswith("|"):
            collected = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                collected.append(lines[index])
                index += 1
            story.extend(make_table(collected))
            continue
        elif line.startswith("!["):
            match = re.fullmatch(r"!\[(.+)\]\((.+)\)", line)
            story.append(figure(*match.groups()))
        elif line.startswith("### "):
            story.append(para(line[4:], "h3"))
        elif line.startswith("## "):
            story.append(para(line[3:], "h2"))
        elif line.startswith("# "):
            story.append(para(line[2:], "title"))
        else:
            story.append(para(line))
        index += 1
    pdf = OUTPUT / "实验报告.pdf"
    document = SimpleDocTemplate(
        str(pdf),
        pagesize=A4,
        leftMargin=42,
        rightMargin=42,
        topMargin=35,
        bottomMargin=51,
        title="实验三：软件实现与构建",
        author="张辰曦 241870077",
    )
    document.build(story, onFirstPage=decorate, onLaterPages=decorate)
    reader = PdfReader(pdf)
    print(f"Built {len(reader.pages)} portrait pages: {pdf}")
    for index, page in enumerate(convert_from_path(str(pdf), dpi=110), 1):
        page.save(QA / f"page-{index}.png")
    sheet = PILImage.new("RGB", (900, 430 * ((len(reader.pages) + 2) // 3)), "#dfe5de")
    for index in range(len(reader.pages)):
        path = QA / f"page-{index + 1}.png"
        image = PILImage.open(path).convert("RGB")
        image.thumbnail((292, 418))
        sheet.paste(image, ((index % 3) * 300 + 4, (index // 3) * 430 + 5))
    sheet.save(QA / "contact-sheet.png")


if __name__ == "__main__":
    main()

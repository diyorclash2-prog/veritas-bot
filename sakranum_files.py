"""Create editable documents and project archives requested in a private chat."""
import io
import json
from pathlib import PurePosixPath
import textwrap
import zipfile

from docx import Document
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_AUTO_SIZE
from pptx.util import Inches, Pt


def create_word(text):
    doc = Document()
    for i, section in enumerate(text.split('\f')):
        if i:
            doc.add_page_break()
        title, _, body = section.strip().partition('\n')
        doc.add_heading(title, level=1)
        for line in body.splitlines():
            doc.add_paragraph(line)
    data = io.BytesIO()
    doc.save(data)
    return data.getvalue()


def create_presentation(text):
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)
    for section in text.split('\f'):
        title, _, body = section.strip().partition('\n')
        if not title:
            continue
        # Split dense sections across slides. The editable text boxes also
        # allow PowerPoint to resize text when the user later edits a slide.
        lines = [line for para in body.splitlines() for line in textwrap.wrap(para, width=78)]
        for start in range(0, max(1, len(lines)), 8):
            slide = deck.slides.add_slide(deck.slide_layouts[6])
            fill = slide.background.fill
            fill.solid()
            fill.fore_color.rgb = RGBColor.from_string('19232B')
            for y, height, size, color, contents in (
                (0.55, 1.4, 36, 'F6CB80', [title]),
                (2.05, 4.95, 24, 'FFFFFF', lines[start:start + 8]),
            ):
                box = slide.shapes.add_textbox(Inches(0.8), Inches(y), Inches(11.75), Inches(height))
                frame = box.text_frame
                frame.word_wrap = True
                frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
                for idx, line in enumerate(contents):
                    p = frame.add_paragraph() if idx else frame.paragraphs[0]
                    p.text = line
                    p.font.name, p.font.size = 'Calibri', Pt(size)
                    p.font.color.rgb = RGBColor.from_string(color)
                    p.space_after = Pt(4)
    if not len(deck.slides):
        raise ValueError('empty presentation')
    data = io.BytesIO()
    deck.save(data)
    return data.getvalue()


def create_project(text):
    files = json.loads(text)
    if not isinstance(files, dict) or not files or len(files) > 100:
        raise ValueError('expected a mapping of project paths to contents')
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, contents in files.items():
            path = PurePosixPath(name)
            if (not path.parts or path.is_absolute() or str(path) != name or '..' in path.parts
                    or any(char in name for char in ('\\', ':', '\0')) or not isinstance(contents, str)):
                raise ValueError('invalid project file')
            archive.writestr(str(path), contents.encode('utf-8'))
    return data.getvalue()

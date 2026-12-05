"""Fill the existing one-page form and give its widgets predictable appearances."""

import math
import unicodedata
from pathlib import Path
from tempfile import TemporaryDirectory

from analyticskit import create_pdf
from fontTools.afmLib import AFM
from fontTools.agl import UV2AGL
from matplotlib import get_data_path
from pypdf import PdfWriter
from pypdf.generic import NameObject, TextStringObject


def pdf_display_text(value):
    text = ' '.join(str(value).split())
    display = []
    for char in text:
        try:
            char.encode('cp1252')
        except UnicodeEncodeError:
            char = unicodedata.normalize('NFKD', char).encode('cp1252', 'ignore').decode('cp1252') or '?'
        display.append(char)
    return ''.join(display)


def fit_field(text, width, size, metrics):
    def advance(char):
        return metrics[UV2AGL.get(ord(char), 'question')][1]

    available = width - 8
    units = sum(map(advance, text))
    if not units or units * size / 1000 <= available:
        return text, size
    size = max(8, math.floor(available * 10000 / units) / 10)
    if units * size / 1000 <= available:
        return text, size
    end = 0
    remaining = available * 1000 / size - advance('…')
    for char in text:
        remaining -= advance(char)
        if remaining < 0:
            break
        end += 1
    return text[:end].rstrip() + '…', size


def fill_trip_pdf(template, output, values):
    metrics = AFM(Path(get_data_path(), 'fonts', 'pdfcorefonts', 'Helvetica.afm'))
    with TemporaryDirectory() as scratch:
        filled = Path(scratch, 'filled.pdf')
        create_pdf(template, filled, values)
        pdf = PdfWriter(clone_from=filled)
        for reference in pdf.pages[0]['/Annots']:
            widget = reference.get_object()
            field = widget.get('/T')
            if field not in values:
                continue
            left, bottom, right, top = map(float, widget['/Rect'])
            width, height = right - left, top - bottom
            size = float(widget['/DA'].split()[1])
            display, size = fit_field(pdf_display_text(values[field]), width, size, metrics)
            widget[NameObject('/DA')] = TextStringObject(f'/Helv {size:g} Tf 0 g')
            # WinAnsi Helvetica and explicit spacing keep the appearance consistent across readers.
            baseline = (height - size) / 2 + size * .22
            encoded = display.encode('cp1252').hex()
            appearance = (f'q 0 0 {width:g} {height:g} re W n '
                          f'/Tx BMC BT /Helv {size:g} Tf 0 g 0 Tc 0 Tw 100 Tz '
                          f'1 0 0 1 4 {baseline:.2f} Tm <{encoded}> Tj ET EMC Q')
            widget['/AP']['/N'].set_data(appearance.encode('ascii'))
        pdf.write(output)

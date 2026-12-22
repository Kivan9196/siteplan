"""Draw an editable 840 × 594 mm title sheet using only CAD primitives."""

FRAME = 'SITEPLAN_FRAME'
NORTH = 'SITEPLAN_NORTH'


def _frame(doc):
    for name, color in [('SHEET_LINE',7), ('SHEET_SHADE',8), ('SHEET_PAGE',7),
                        ('SHEET_LABEL',7), ('SHEET_NORTH',7)]:
        if name not in doc.layers:
            doc.layers.add(name, color=color)
    for style, face in [('SHEET_TITLE','malgunbd.ttf'), ('SHEET_TEXT','malgun.ttf')]:
        if style not in doc.styles:
            doc.styles.add(style, font=face)
    sheet = doc.blocks.new(FRAME)
    line = dict(layer='SHEET_LINE')
    hair = dict(layer='SHEET_SHADE')
    label = dict(layer='SHEET_LABEL', style='SHEET_TEXT')
    title = dict(layer='SHEET_LABEL', style='SHEET_TITLE')

    def box(x1, y1, x2, y2, width):
        sheet.add_lwpolyline([(x1,y1), (x2,y1), (x2,y2), (x1,y2)],
                             close=True, dxfattribs=dict(line, const_width=width))

    # The map frame is also the default clipping rectangle in the page settings.
    box(0, 0, 840, 594, 0)
    box(34, 42.621, 820, 538, .40)

    # Project header with a free area to the left for the user's own mark.
    sheet.add_line((34,576), (820,576), dxfattribs=hair)
    sheet.add_lwpolyline([(88,546), (88,569)], dxfattribs=dict(line, const_width=1.6))
    sheet.add_attdef('PROJECT', (97,551), '사업명', height=11,
                     dxfattribs=dict(title, prompt='사업명'))

    # Keep title, scale and sheet number below the map. The bottom left is
    # open for notes and attribution supplied by the drawing author.
    sheet.add_line((34,13), (820,13), dxfattribs=hair)
    for x in (430,686,770):
        sheet.add_line((x,13), (x,36), dxfattribs=hair)
    for x, text in [(436,'도면명'), (692,'축척'), (776,'도면번호')]:
        sheet.add_text(text, height=4, dxfattribs=label).set_placement((x,31))
    sheet.add_attdef('DWGTITLE', (436,17), '지적도', height=8,
                     dxfattribs=dict(title, prompt='도면명'))
    sheet.add_attdef('SCALE', (692,17), '1/500', height=7,
                     dxfattribs=dict(label, prompt='축척'))
    sheet.add_attdef('PAGE', (776,17), '01', height=8,
                     dxfattribs=dict(title, layer='SHEET_PAGE', prompt='도면번호'))


def _north(doc):
    from ezdxf.enums import TextEntityAlignment
    arrow = doc.blocks.new(NORTH)
    mark = dict(layer='SHEET_NORTH')
    arrow.add_circle((0,0), 13, dxfattribs=mark)
    arrow.add_lwpolyline([(0,16), (-6,-11), (0,-6), (6,-11)],
                         close=True, dxfattribs=dict(mark, const_width=.45))
    arrow.add_solid([(0,16), (0,-6), (-6,-11)], dxfattribs=mark)
    arrow.add_text('N', height=5, dxfattribs=dict(mark, style='SHEET_TITLE')).set_placement(
        (0,19), align=TextEntityAlignment.CENTER)


def create(doc):
    _frame(doc)
    _north(doc)
    return [FRAME, NORTH]

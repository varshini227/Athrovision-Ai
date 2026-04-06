from reportlab.platypus import SimpleDocTemplate, Paragraph

def create_pdf(text):

    doc = SimpleDocTemplate("report.pdf")

    elements=[]

    elements.append(Paragraph(text))

    doc.build(elements)

    return "report.pdf"
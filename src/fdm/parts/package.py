"""Millimetre mesh objects for design exchange, without printer settings."""

from zipfile import ZipFile, ZIP_DEFLATED


def write_3mf(target, parts, colors=None):
    from xml.etree import ElementTree as ET

    model = ET.Element(
        "model",
        xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02",
        unit="millimeter",
    )
    resources = ET.SubElement(model, "resources")
    if colors:
        bases = ET.SubElement(resources, "basematerials", id="1")
        slots = list(dict.fromkeys(colors.values()))
        for name, color in enumerate(slots, 1):
            ET.SubElement(bases, "base", name=f"Color {name}", displaycolor=color)
    build = ET.SubElement(model, "build")
    for i, (name, part) in enumerate(parts.items(), 2):
        obj = ET.SubElement(
            resources,
            "object",
            id=str(i),
            name=name,
            type="model",
        )
        if colors:
            obj.attrib.update(pid="1", pindex=str(slots.index(colors[name])))
        mesh = ET.SubElement(obj, "mesh")
        vs = ET.SubElement(mesh, "vertices")
        fs = ET.SubElement(mesh, "triangles")
        for x, y, z in part.vertices:
            ET.SubElement(vs, "vertex", x=str(x), y=str(y), z=str(z))
        for a, b, c in part.faces:
            ET.SubElement(fs, "triangle", v1=str(a), v2=str(b), v3=str(c))
        ET.SubElement(build, "item", objectid=str(i))
    with ZipFile(target, "w", ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>',
        )
        archive.writestr(
            "_rels/.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>',
        )
        archive.writestr(
            "3D/3dmodel.model",
            ET.tostring(model, encoding="utf-8", xml_declaration=True),
        )

"""Minimum triangle validity for 3MF and STL, not a manifold/printability proof."""
import math
import re
import struct


def point(values):
    p=tuple(float(v) for v in values)
    if len(p)!=3 or not all(math.isfinite(v) for v in p):
        raise ValueError('Invalid vertex coordinates')
    return p


def triangle(a,b,c):
    u=tuple(y-x for x,y in zip(a,b))
    v=tuple(y-x for x,y in zip(a,c))
    cross=(u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0])
    if not all(math.isfinite(x) for x in cross) or not any(cross):
        raise ValueError('Degenerate triangle (zero or non-finite area)')


def model_triangles(roots):
    count=0
    for root in roots:
        for mesh in root.findall('.//{*}mesh'):
            vertices=[point([v.attrib[k] for k in ('x','y','z')]) for v in mesh.findall('./{*}vertices/{*}vertex')]
            faces=mesh.findall('./{*}triangles/{*}triangle')
            if not vertices or not faces:
                raise ValueError('Empty 3MF mesh')
            for face in faces:
                ids=[int(face.attrib[k]) for k in ('v1','v2','v3')]
                if min(ids)<0 or max(ids)>=len(vertices):
                    raise ValueError('3MF triangle index out of range')
                triangle(*(vertices[i] for i in ids))
                count+=1
    if not count:
        raise ValueError('3MF contains no mesh triangles')
    return count


def stl_triangles(p,size):
    with p.open('rb') as f:
        header=f.read(84)
        if len(header)==84:
            n=struct.unpack('<I',header[80:84])[0]
            if size==84+50*n:
                if not n:
                    raise ValueError('Binary STL has no facets')
                for _ in range(n):
                    values=struct.unpack('<12fH',f.read(50))
                    triangle(*(point(values[i:i+3]) for i in (3,6,9)))
                return n
    # Strict facet grammar, streamed rather than loading an entire ASCII file.
    state='solid'
    vertices=[]
    count=0
    with p.open(encoding='ascii') as f:
        for line in f:
            words=line.strip().lower().split()
            if not words:
                continue
            if state=='solid' and words[0]=='solid':
                state='facet'
            elif state=='facet' and words[0]=='endsolid':
                state='solid'
            elif state=='facet' and words[:2]==['facet','normal'] and len(words)==5:
                point(words[2:])
                vertices=[]
                state='loop'
            elif state=='loop' and words==['outer','loop']:
                state='vertex'
            elif state=='vertex' and words[0]=='vertex' and len(words)==4 and len(vertices)<3:
                vertices.append(point(words[1:]))
            elif state=='vertex' and words==['endloop'] and len(vertices)==3:
                state='endfacet'
            elif state=='endfacet' and words==['endfacet']:
                triangle(*vertices)
                count+=1
                state='facet'
            else:
                raise ValueError('Invalid ASCII STL facet/vertex syntax')
    if state!='solid' or not count:
        raise ValueError('ASCII STL contains no complete facets')
    return count


# Strip comments, allow line numbers and compact words (G1X2E0.5).
_MOTION=re.compile(r'^\s*(?:N\d+\s*)?G0?[01](?=\s|[A-Z]|$)',re.I)
_EXTRUSION=re.compile(r'E\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?=\s|[A-Z*]|$)',re.I)


def has_extrusion(stream):
    for raw in stream:
        line=raw.decode('ascii',errors='replace').split(';',1)[0]
        line=re.sub(r'\([^)]*\)','',line)
        match=_MOTION.match(line)
        if match and _EXTRUSION.search(line[match.end():]):
            return True
    return False

"""Structural validation only. Not a proof of geometric or manufacturing validity."""
import json
import struct
import zipfile
from xml.etree import ElementTree as ET
from ..core import common as C
from ..core.artifact import files
from .geometry import model_triangles, stl_triangles, has_extrusion
S=C.STAGES
MODELS={".glb",".stl",".obj",".3mf",".blend",".ply"}

def check_file(p,package=False,sliced=False):
    result={'file':str(p.name),'ok':False,'detail':'','bytes':p.stat().st_size}
    try:
        ext=p.suffix.lower()
        if result['bytes']==0:
            raise ValueError('empty file')
        if ext=='.glb':
            with p.open('rb') as f:
                magic,ver,length=struct.unpack('<4sII',f.read(12))
                n,tag=struct.unpack('<I4s',f.read(8))
                if magic!=b'glTF' or ver!=2 or length!=result['bytes'] or tag!=b'JSON' or n>length-20:
                    raise ValueError('invalid GLB header')
                d=json.loads(f.read(n))
                if not d.get('meshes'):
                    raise ValueError('GLB has no meshes')
                result['meshes']=len(d['meshes'])
        elif ext=='.3mf':
            with zipfile.ZipFile(p) as z:
                if z.testzip():
                    raise ValueError('ZIP CRC failure')
                names=z.namelist()
                models=[n for n in names if n.lower().endswith('.model')]
                if len({name.casefold() for name in names})!=len(names):
                    raise ValueError('Duplicate 3MF archive member')
                if '[Content_Types].xml' not in names or not models:
                    raise ValueError('missing 3MF model/content types')
                roots=[ET.fromstring(z.read(n)) for n in models]
                result['triangles']=model_triangles(roots)
                if not any(root.findall('.//{*}item') for root in roots):
                    raise ValueError('3MF contains no build items')
                if package:
                    if not {'Metadata/project_settings.config','Metadata/model_settings.config'}<=set(names):
                        raise ValueError('missing Bambu project settings')
                    json.loads(z.read('Metadata/project_settings.config'))
                    ET.fromstring(z.read('Metadata/model_settings.config'))
                if sliced:
                    gcodes=[n for n in names if n.lower().endswith('.gcode')]
                    if not gcodes:
                        raise ValueError('no embedded G-code')
                    from ..slicing.motion import supports_bambu_controls
                    bambu_profile = supports_bambu_controls(z)
                    for name in gcodes:
                        with z.open(name) as stream:
                            if not has_extrusion(stream, bambu_profile=bambu_profile):
                                raise ValueError('G-code contains no extrusion motion: '+name)
        elif ext=='.stl':
            result['triangles']=stl_triangles(p,result['bytes'])
        elif ext=='.obj':
            with p.open(encoding='utf-8',errors='replace') as f:
                v=face=0
                for line in f:
                    v+=line.lstrip().startswith('v ')
                    face+=line.lstrip().startswith('f ')
                if v<3 or not face:
                    raise ValueError('OBJ has no geometry')
        elif ext=='.json':
            C.load(p)
        elif ext=='.png':
            with p.open('rb') as f:
                if f.read(8)!=b'\x89PNG\r\n\x1a\n':
                    raise ValueError('invalid PNG signature')
        result.update(ok=True,detail='structural check only')
    except (ValueError,OSError,KeyError,TypeError,OverflowError,struct.error,zipfile.BadZipFile,ET.ParseError) as e:
        result['detail']=str(e)
    return result

def check_stage(r,s):
    fs=files(r/s)
    if not fs:
        raise ValueError('No stage outputs: '+s)
    if s in (S[1],S[2],S[3],S[4]) and not any(x.suffix.lower() in MODELS for x in fs):
        raise ValueError('Stage requires a mesh/model: '+s)
    if s in (S[5],S[6]) and not any(x.suffix.lower()=='.3mf' for x in fs):
        raise ValueError('Stage requires a 3MF: '+s)
    if s==S[0] and not any(x.suffix.lower() in ('.png','.jpg','.jpeg','.webp') for x in fs):
        raise ValueError('Views require images')
    reports=[check_file(x,package=s==S[5] and x.suffix.lower()=='.3mf',sliced=s==S[6] and x.suffix.lower()=='.3mf') for x in fs]
    bad=[x for x in reports if not x['ok']]
    if bad:
        raise ValueError('Invalid output: '+json.dumps(bad,ensure_ascii=False))
    return reports

"""Image admission reuses assets and checks real bytes, never caller-supplied paths."""
import hashlib
import io
import warnings
from PIL import Image, UnidentifiedImageError
from fastapi import HTTPException
from .repository import DATA_DIR

MAX_BYTES = 15 * 1024 * 1024
MAX_PIXELS = 32_000_000
MIMES = {'PNG':'image/png', 'JPEG':'image/jpeg', 'WEBP':'image/webp'}


def inspect_image(db, project_id, asset_id, register=False):
    row=db.execute('SELECT * FROM assets WHERE id=? AND project_id=?',(asset_id,project_id)).fetchone()
    if row is None: raise HTTPException(404, '图片不存在或不属于当前项目')
    if row['media_type'] not in MIMES.values(): raise HTTPException(422, '视觉槽位只接受 PNG/JPEG/WebP 图片')
    root=(DATA_DIR/'media').resolve()
    if not row['url'].startswith('/media/'): raise HTTPException(422, '图片存储地址无效')
    path=(root/row['url'].removeprefix('/media/')).resolve()
    if not path.is_relative_to(root): raise HTTPException(422, '图片路径越界')
    try:
        if not path.is_file() or path.stat().st_size > MAX_BYTES: raise HTTPException(422, '图片不可读取或超过15MB')
        with path.open('rb') as file: data=file.read(MAX_BYTES+1)
    except OSError: raise HTTPException(422, '图片文件不可读取') from None
    if not data or len(data)>MAX_BYTES: raise HTTPException(422, '图片为空或超过15MB')
    sha=hashlib.sha256(data).hexdigest()
    previous=db.execute('SELECT * FROM visual_images WHERE asset_id=?',(asset_id,)).fetchone()
    if previous and previous['sha256']!=sha: raise HTTPException(409, '图片内容已变化，锁定的资产不可覆盖；请重新上传')
    if row['size_bytes']!=len(data): raise HTTPException(422, '图片大小与上传记录不一致')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as im:
                width,height=im.size; mime=MIMES.get(im.format)
                if width<16 or height<16 or width>8192 or height>8192 or width*height>MAX_PIXELS: raise ValueError('dimensions')
                if getattr(im,'n_frames',1)!=1 or mime!=row['media_type']: raise ValueError('mime or animated')
                im.verify()
            with Image.open(io.BytesIO(data)) as im: im.load()
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise HTTPException(422, '图片无法完整解码、格式不符或尺寸不支持') from None
    info={'asset_id':asset_id,'sha256':sha,'width':width,'height':height,'media_type':mime,'byte_size':len(data)}
    if register and not previous:
        db.execute('INSERT INTO visual_images VALUES(?,?,?,?,?,?,?)',(asset_id,project_id,sha,width,height,mime,len(data)))
    return info


def public_image(db, info):
    row=db.execute('SELECT url,filename FROM assets WHERE id=?',(info['asset_id'],)).fetchone()
    return {**info, 'url':row['url'] if row else None,'filename':row['filename'] if row else None}

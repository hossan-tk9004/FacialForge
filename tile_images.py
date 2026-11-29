"""Deterministic 3x2 image packing/splitting using Blender's bundled image codec + numpy.

Run only on Blender's main thread. No render, AI, subprocess, install or scene changes.
All writes are new artifacts; source images and generated sheets remain intact.
"""
import struct
from pathlib import Path

import bpy
import numpy as np

ANGLES=('front','left_45','right_45','left_90','right_90')
COLS,ROWS,SIZE=3,2,512
BACKGROUND=(0.18,0.18,0.18,1.0)


def dimensions(path):
    image=bpy.data.images.load(str(path),check_existing=False)
    try:
        size=tuple(image.size)
        if min(size)<1:
            raise ValueError('画像を読み込めません: '+str(path))
        return size
    finally:
        bpy.data.images.remove(image)


def pixels(path, fit=None):
    image=bpy.data.images.load(str(path),check_existing=False)
    try:
        width,height=tuple(image.size)
        if min(width,height)<1:
            raise ValueError('画像を読み込めません: '+str(path))
        if fit:
            factor=min(fit/width,fit/height)
            width,height=max(1,round(width*factor)),max(1,round(height*factor))
            image.scale(width,height)
        data=np.empty(width*height*4,dtype=np.float32)
        image.pixels.foreach_get(data)
        return data.reshape(height,width,4)
    finally:
        bpy.data.images.remove(image)


def write_png(path, data, size=None):
    path=Path(path)
    if path.exists():
        raise ValueError('既存画像は上書きしません: '+str(path))
    height,width=data.shape[:2]
    image=bpy.data.images.new('FF_Tile_IO',width=width,height=height,alpha=True)
    try:
        image.pixels.foreach_set(np.ascontiguousarray(data,dtype=np.float32).ravel())
        if size and (width,height)!=(size,size):
            image.scale(size,size)
        image.file_format='PNG'
        image.save(filepath=str(path))
    finally:
        bpy.data.images.remove(image)
    raw=path.read_bytes();pos=8;chunks=[]
    while pos<len(raw):
        count=struct.unpack_from('>I',raw,pos)[0]
        if raw[pos+4:pos+8]!=b'eXIf':
            chunks.append(raw[pos:pos+12+count])
        pos+=12+count
    path.write_bytes(raw[:8]+b''.join(chunks))
    return str(path)


def pack(paths, output, size=SIZE):
    if set(paths)!=set(ANGLES):
        raise ValueError('タイル入力は5方向すべて必要です')
    canvas=np.empty((ROWS*size,COLS*size,4),dtype=np.float32)
    canvas[:]=BACKGROUND
    for index,angle in enumerate(ANGLES):
        data=pixels(paths[angle],fit=size)
        height,width=data.shape[:2]
        x=(index%COLS)*size+(size-width)//2
        # Blender pixels have their origin at the lower left; layout order is top-left.
        y=(ROWS-1-index//COLS)*size+(size-height)//2
        canvas[y:y+height,x:x+width]=data
    return write_png(output,canvas)


def split(sheet, folder, size=SIZE):
    data=pixels(sheet)
    height,width=data.shape[:2]
    if abs((width/height)/(COLS/ROWS)-1)>.03:
        raise ValueError('生成タイルの縦横比が3:2ではありません。分割を停止しました。元画像を確認してください')
    folder=Path(folder)
    folder.mkdir(parents=True,exist_ok=True)
    result={}
    for index,angle in enumerate(ANGLES):
        col,row=index%COLS,index//COLS
        x0,x1=round(col*width/COLS),round((col+1)*width/COLS)
        y0,y1=height-round((row+1)*height/ROWS),height-round(row*height/ROWS)
        result[angle]=write_png(folder/(angle+'.png'),data[y0:y1,x0:x1],size=size)
    return result


def normalize(source, output, size=SIZE):
    # Contain, never stretch a non-square image or crop away the face.
    data=pixels(source,fit=size)
    height,width=data.shape[:2]
    canvas=np.empty((size,size,4),dtype=np.float32);canvas[:]=BACKGROUND
    y,x=(size-height)//2,(size-width)//2
    canvas[y:y+height,x:x+width]=data
    return write_png(output,canvas)


def png_dimensions(path):
    # Cheap verification without creating any Blender datablock.
    with Path(path).open('rb') as stream:
        header=stream.read(24)
    if not header.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('PNGではありません')
    return struct.unpack('>II',header[16:24])

"""Offline recognition of individual lines inside ruled timetable columns."""
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np


@lru_cache(maxsize=1)
def recognizer():
    import rapidocr_onnxruntime
    from rapidocr_onnxruntime.ch_ppocr_v3_rec.text_recognize import TextRecognizer
    model=Path(rapidocr_onnxruntime.__file__).parent/"models"/"ch_PP-OCRv3_rec_infer.onnx"
    return TextRecognizer(dict(model_path=str(model),use_cuda=False,rec_img_shape=[3,48,320],rec_batch_num=8))


def column_ocr(image, columns, width, height):
    ih,iw=image.shape[:2]
    sx,sy=iw/width,ih/height
    top,bottom=columns[0][2][0],columns[0][2][-1]
    regions=[(0,width,0,top-5)]
    regions.extend((l+3,r-3,top-5,bottom+4) for l,r,_ in columns)
    crops,boxes=[],[]
    for left,right,top,bottom in regions:
        x,y=int(left*sx),max(0,int(top*sy))
        crop=image[y:int(bottom*sy),x:int(right*sx)]
        gray=cv2.cvtColor(crop,cv2.COLOR_BGR2GRAY)
        ink=cv2.threshold(gray,185,255,cv2.THRESH_BINARY_INV)[1]
        # Line segments detected in the supplied column, including tilted scan borders.
        lines=cv2.HoughLinesP(ink,1,np.pi/360,threshold=max(30,ink.shape[1]//4),
                              minLineLength=ink.shape[1]*.55,maxLineGap=5)
        if lines is not None:
            for x1,y1,x2,y2 in lines.reshape(-1,4):
                if abs(y2-y1)<=max(4,(x2-x1)*.04):
                    cv2.line(ink,(x1,y1),(x2,y2),0,4)
        active=np.flatnonzero((ink>0).sum(axis=1)>max(2,ink.shape[1]*.009))
        for run in np.split(active,np.flatnonzero(np.diff(active)>2)+1):
            if len(run)<4:
                continue
            t,b=int(run[0]),int(run[-1])+1
            xs=np.flatnonzero((ink[t:b]>0).sum(axis=0)>1)
            if len(xs)<4 or b-t<6:
                continue
            l,r=int(xs[0]),int(xs[-1])+1
            if r-l<4:
                continue
            sample=crop[max(0,t-2):b+2,max(0,l-2):r+2]
            crops.append(sample)
            boxes.append(dict(x=x+l,y=y+(t+b)/2,w=r-l,h=b-t,pageWidth=iw,pageHeight=ih))
    if crops:
        labels,_=recognizer()(crops)
        for box,(text,score) in zip(boxes,labels):
            box.update(text=text,confidence=float(score))
    return boxes

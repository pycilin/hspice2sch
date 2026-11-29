# -*- coding: utf-8 -*-
"""在 Spyder 按 F5 測試 hspice2sch.py: 會產生 NAND2 的拖曳編輯頁並用瀏覽器打開"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from hspice2sch import convert  # noqa: E402

convert(os.path.join(HERE, 'examples', 'textbook', '02_nand2.sp'), edit=True,
        output=os.path.join(HERE, 'examples', 'spyder_nand2_edit.html'))
print('Spyder 測試成功!')

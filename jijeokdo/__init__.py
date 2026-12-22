# -*- coding: utf-8 -*-
"""지적도 및 대지 생성 자동 생성 도구."""
import os

__version__ = "1.19.0-rc10"

# 프로그램 폴더(이 패키지의 상위). 버전마다 바뀐다.
PROG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def home():
    from .preferences import directory
    return str(directory())


def config_dir():
    """설정 폴더. JIJEOK_HOME/config 가 있으면 그것, 없으면 프로그램 폴더의 config."""
    d = os.path.join(home(), 'config')
    return d if os.path.isdir(d) else os.path.join(PROG, 'config')


def assets_dir():
    return os.path.join(home(), 'assets')

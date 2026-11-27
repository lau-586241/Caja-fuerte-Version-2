import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.path.join(BASE_DIR, 'Data')
MODELO_DIR = os.path.join(BASE_DIR, 'modelo')
MODELO_PATH = os.path.join(MODELO_DIR, 'modeloLBPHFace.xml')
ETIQUETAS_PATH = os.path.join(MODELO_DIR, 'etiquetas.txt')
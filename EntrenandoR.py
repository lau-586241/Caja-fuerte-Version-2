import os
import cv2
import numpy as np

from config import DATA_PATH, MODELO_DIR, MODELO_PATH, ETIQUETAS_PATH

# Si falta la librería correcta, avisa claro
if not hasattr(cv2, 'face'):
    raise SystemExit(
        'Falta la librería correcta de OpenCV.\n'
        'Ejecuta estos comandos:\n'
        '  python -m pip uninstall opencv-python opencv-contrib-python opencv-python-headless -y\n'
        '  python -m pip install opencv-contrib-python')

if not os.path.isdir(DATA_PATH):
    raise SystemExit(f'No existe la carpeta de datos:\n{DATA_PATH}\n'
                     'Crea la carpeta Data y captura rostros primero (capture_rostros.py).')

# sorted() para que el orden sea siempre el mismo
personas = sorted(d for d in os.listdir(DATA_PATH)
                  if os.path.isdir(os.path.join(DATA_PATH, d)))
print('Lista de personas:', personas)

labels, faces = [], []
for label, nombre in enumerate(personas):
    carpeta = os.path.join(DATA_PATH, nombre)
    cantidad = 0
    for archivo in os.listdir(carpeta):
        if not archivo.lower().endswith(('.jpg', '.jpeg', '.png')):
            continue
        img = cv2.imread(os.path.join(carpeta, archivo), 0)
        if img is None:
            continue
        # Todas las fotos deben tener el mismo tamaño
        img = cv2.resize(img, (150, 150))
        faces.append(img)
        labels.append(label)
        cantidad += 1
    print(f'  {nombre}: {cantidad} fotos')

if not faces:
    raise SystemExit('No hay imágenes para entrenar. Captura rostros primero.')

print(f'Entrenando con {len(faces)} fotos...')
recognizer = cv2.face.LBPHFaceRecognizer_create()
recognizer.train(faces, np.array(labels))

os.makedirs(MODELO_DIR, exist_ok=True)
recognizer.write(MODELO_PATH)

# Guardamos los nombres en el mismo orden en que se entrenó
with open(ETIQUETAS_PATH, 'w', encoding='utf-8') as f:
    f.write('\n'.join(personas))

print('Modelo guardado en:', MODELO_PATH)
print('Nombres guardados en:', ETIQUETAS_PATH)
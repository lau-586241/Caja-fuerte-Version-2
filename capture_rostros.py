import os
import re
import time
import urllib.request
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import cv2

from config import DATA_PATH

# Carpeta donde se guardan las fotos de cada persona
RUTA_DEFECTO = DATA_PATH
TAM_ROSTRO = (150, 150)
INTERVALO_CAPTURA = 0.10  # segundos mínimos entre fotos (evita fotos casi idénticas)

NOMBRE_CASCADE = 'haarcascade_frontalface_default.xml'
URL_CASCADE = ('https://raw.githubusercontent.com/opencv/opencv/master/'
               'data/haarcascades/' + NOMBRE_CASCADE)


def cargar_clasificador():
    """Busca el detector de rostros. Si no lo encuentra, lo descarga."""
    carpeta = os.path.dirname(os.path.abspath(__file__))
    ruta_local = os.path.join(carpeta, NOMBRE_CASCADE)

    candidatos = [ruta_local, os.path.join(cv2.data.haarcascades, NOMBRE_CASCADE)]
    for ruta in candidatos:
        if os.path.isfile(ruta):
            clasificador = cv2.CascadeClassifier(ruta)
            if not clasificador.empty():
                return clasificador

    # No estaba en ningún lado: se descarga a la carpeta del proyecto
    try:
        urllib.request.urlretrieve(URL_CASCADE, ruta_local)
    except Exception as e:
        raise RuntimeError(
            'No se encontró el detector de rostros y no se pudo descargar.\n'
            f'Revisa tu internet o descarga a mano el archivo {NOMBRE_CASCADE} '
            f'y ponlo en:\n{carpeta}\n\nDetalle: {e}')

    clasificador = cv2.CascadeClassifier(ruta_local)
    if clasificador.empty():
        raise RuntimeError(f'El archivo {NOMBRE_CASCADE} se descargó mal. '
                           'Bórralo y vuelve a intentar.')
    return clasificador


def siguiente_indice(carpeta):
    """Devuelve el siguiente número libre para no sobrescribir fotos existentes."""
    mayor = -1
    for archivo in os.listdir(carpeta):
        m = re.match(r'rostro_(\d+)\.jpg$', archivo)
        if m:
            mayor = max(mayor, int(m.group(1)))
    return mayor + 1


def capturar_rostros(nombre, ruta_base, total_fotos):
    """Abre la cámara y guarda `total_fotos` rostros. Devuelve cuántos guardó."""
    clasificador = cargar_clasificador()  # primero el detector, antes de crear carpetas

    ruta_persona = os.path.join(ruta_base, nombre)
    os.makedirs(ruta_persona, exist_ok=True)
    indice = siguiente_indice(ruta_persona)

    cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)
    if not cap.isOpened():
        raise RuntimeError('No se pudo abrir la cámara. Verifica que no la use otra aplicación.')

    guardadas = 0
    ultima_captura = 0.0
    ventana = 'Captura de rostros  |  ESC o S para terminar'

    while guardadas < total_fotos:
        ret, frame = cap.read()
        if not ret:
            break

        # Redimensionar a 640 de ancho manteniendo proporción
        alto, ancho = frame.shape[:2]
        frame = cv2.resize(frame, (640, int(alto * 640 / ancho)))
        gris = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        frame_aux = frame.copy()

        rostros = clasificador.detectMultiScale(gris, 1.3, 5)

        # Se usa solo el rostro más grande para no guardar falsos positivos
        if len(rostros) > 0:
            x, y, w, h = max(rostros, key=lambda r: r[2] * r[3])
            cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 0), 2)

            ahora = time.time()
            if ahora - ultima_captura >= INTERVALO_CAPTURA:
                rostro = cv2.resize(frame_aux[y:y + h, x:x + w], TAM_ROSTRO,
                                    interpolation=cv2.INTER_CUBIC)
                cv2.imwrite(os.path.join(ruta_persona, f'rostro_{indice}.jpg'), rostro)
                indice += 1
                guardadas += 1
                ultima_captura = ahora

        # Información en pantalla
        cv2.putText(frame, f'{nombre}: {guardadas}/{total_fotos}', (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)
        barra = int(620 * guardadas / total_fotos)
        cv2.rectangle(frame, (10, 45), (630, 60), (60, 60, 60), 1)
        cv2.rectangle(frame, (10, 45), (10 + barra, 60), (0, 255, 0), -1)

        cv2.imshow(ventana, frame)
        k = cv2.waitKey(1)
        if k == 27 or k == ord('s'):
            break
        # Si el usuario cierra la ventana con la X
        if cv2.getWindowProperty(ventana, cv2.WND_PROP_VISIBLE) < 1:
            break

    cap.release()
    cv2.destroyAllWindows()
    return guardadas


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('Registro de rostros')
        self.resizable(False, False)

        self.var_nombre = tk.StringVar()
        self.var_fotos = tk.IntVar(value=300)
        self.var_ruta = tk.StringVar(value=RUTA_DEFECTO)

        marco = ttk.Frame(self, padding=20)
        marco.grid()

        ttk.Label(marco, text='Registro de nueva persona',
                  font=('Segoe UI', 14, 'bold')).grid(row=0, column=0, columnspan=3, pady=(0, 15))

        ttk.Label(marco, text='Nombre:').grid(row=1, column=0, sticky='w', pady=5)
        entrada = ttk.Entry(marco, textvariable=self.var_nombre, width=35)
        entrada.grid(row=1, column=1, columnspan=2, sticky='we', pady=5)
        entrada.focus()

        ttk.Label(marco, text='Número de fotos:').grid(row=2, column=0, sticky='w', pady=5)
        ttk.Spinbox(marco, from_=10, to=1000, increment=10, textvariable=self.var_fotos,
                    width=10).grid(row=2, column=1, sticky='w', pady=5)

        ttk.Label(marco, text='Carpeta de datos:').grid(row=3, column=0, sticky='w', pady=5)
        ttk.Entry(marco, textvariable=self.var_ruta, width=35).grid(row=3, column=1, pady=5)
        ttk.Button(marco, text='Examinar...', command=self.elegir_ruta).grid(
            row=3, column=2, padx=(5, 0))

        ttk.Button(marco, text='Iniciar captura', command=self.iniciar).grid(
            row=4, column=0, columnspan=3, pady=(20, 5), ipadx=20, ipady=5)

        ttk.Label(marco, text='Durante la captura: ESC o S para terminar antes.',
                  foreground='gray').grid(row=5, column=0, columnspan=3)

        self.bind('<Return>', lambda e: self.iniciar())

    def elegir_ruta(self):
        inicial = self.var_ruta.get()
        if not os.path.isdir(inicial):
            inicial = os.path.dirname(os.path.abspath(__file__))
        ruta = filedialog.askdirectory(initialdir=inicial,
                                       title='Selecciona la carpeta de datos')
        if ruta:
            self.var_ruta.set(ruta)

    def iniciar(self):
        nombre = self.var_nombre.get().strip()
        ruta = self.var_ruta.get().strip()

        # Validaciones
        if not nombre:
            messagebox.showwarning('Falta el nombre', 'Escribe el nombre de la persona.')
            return
        if not re.match(r'^[\w\- ]+$', nombre):
            messagebox.showwarning(
                'Nombre no válido',
                'Usa solo letras, números, espacios, guiones o guion bajo.')
            return
        try:
            total = int(self.var_fotos.get())
            if total <= 0:
                raise ValueError
        except (ValueError, tk.TclError):
            messagebox.showwarning('Número no válido',
                                   'El número de fotos debe ser un entero mayor que 0.')
            return
        if not ruta:
            messagebox.showwarning('Falta la carpeta', 'Selecciona la carpeta de datos.')
            return

        # Si la persona ya existe, preguntar antes de agregar más fotos
        carpeta = os.path.join(ruta, nombre)
        if os.path.exists(carpeta):
            existentes = len([f for f in os.listdir(carpeta) if f.lower().endswith('.jpg')])
            if not messagebox.askyesno(
                    'La carpeta ya existe',
                    f'"{nombre}" ya tiene {existentes} fotos.\n'
                    f'¿Quieres agregar {total} fotos más (sin borrar las anteriores)?'):
                return

        self.withdraw()  # Oculta el formulario mientras se usa la cámara
        try:
            guardadas = capturar_rostros(nombre, ruta, total)
            self.deiconify()
            messagebox.showinfo('Captura finalizada',
                                f'Se guardaron {guardadas} fotos de "{nombre}" en:\n{carpeta}\n\n'
                                'Recuerda correr 2_entrenar.py para actualizar el modelo.')
            self.var_nombre.set('')
        except Exception as e:
            self.deiconify()
            messagebox.showerror('Error', str(e))


if __name__ == '__main__':
    App().mainloop()
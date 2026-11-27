import os
import time
import math
import hmac
import threading
import urllib.request
import tkinter as tk
from tkinter import ttk, messagebox

import cv2

from config import MODELO_PATH, ETIQUETAS_PATH

# Librerías opcionales: si no están instaladas, el programa sigue funcionando
try:
    import serial
    import serial.tools.list_ports
except ImportError:
    serial = None

try:
    import pyttsx3
except ImportError:
    pyttsx3 = None

try:
    import winsound  # solo Windows: pitidos de la cuenta regresiva
except ImportError:
    winsound = None

# ----------------------------- CONFIGURACIÓN -----------------------------
CONTRASENA = '123'
MAX_INTENTOS = 3
SEGUNDOS_BLOQUEO = 30        # bloqueo temporal tras superar los intentos fallidos

PUERTO_ARDUINO = 'COM3'      # puerto preferido (en pantalla puedes elegir otro)
BAUDIOS = 9600

# Umbrales según el modelo (LBPH: 58 | EigenFaces: 5700 | FisherFaces: 500)
UMBRAL = 58

FRAMES_CONFIRMACION = 5      # cuadros seguidos con la misma persona antes de abrir
SEGUNDOS_APERTURA = 10       # tiempo que la caja permanece abierta
SEGUNDOS_ESPERA_ROSTRO = 30  # si nadie es reconocido en este tiempo, se vuelve a bloquear

ANCHO_VIDEO, ALTO_VIDEO = 640, 480

# Protocolo con el Arduino/ESP32
CMD_ABRIR = b'B'   # LED azul ON, LED rojo OFF, servo a 90°
CMD_CERRAR = b'A'  # LED rojo ON, LED azul OFF, servo a 0°

# Detector de rostros
NOMBRE_CASCADE = 'haarcascade_frontalface_default.xml'
URL_CASCADE = ('https://raw.githubusercontent.com/opencv/opencv/master/'
               'data/haarcascades/' + NOMBRE_CASCADE)
# -------------------------------------------------------------------------


def cargar_clasificador():
    """Busca el detector de rostros. Si no lo encuentra, lo descarga.
    Devuelve (clasificador, mensaje_de_error)."""
    carpeta = os.path.dirname(os.path.abspath(__file__))
    ruta_local = os.path.join(carpeta, NOMBRE_CASCADE)

    for ruta in (ruta_local, os.path.join(cv2.data.haarcascades, NOMBRE_CASCADE)):
        if os.path.isfile(ruta):
            clasificador = cv2.CascadeClassifier(ruta)
            if not clasificador.empty():
                return clasificador, None

    # No estaba en ningún lado: se descarga a la carpeta del proyecto
    try:
        urllib.request.urlretrieve(URL_CASCADE, ruta_local)
    except Exception as e:
        return None, ('No se encontró el detector de rostros y no se pudo descargar.\n'
                      f'Revisa tu internet o descarga a mano {NOMBRE_CASCADE} '
                      f'y ponlo en:\n{carpeta}\n\nDetalle: {e}')

    clasificador = cv2.CascadeClassifier(ruta_local)
    if clasificador.empty():
        return None, (f'El archivo {NOMBRE_CASCADE} se descargó mal.\n'
                      'Bórralo y vuelve a intentar.')
    return clasificador, None


# -------------------------------- ARDUINO --------------------------------
class Arduino:
    """Envoltorio del puerto serial. Si no hay conexión, simplemente no hace nada."""

    def __init__(self):
        self.ser = None
        self.puerto = None

    @staticmethod
    def listar_puertos():
        """Lista de (dispositivo, descripción) de los puertos seriales disponibles."""
        if serial is None:
            return []
        return [(p.device, p.description) for p in serial.tools.list_ports.comports()]

    def conectar(self, puerto, baudios):
        """Devuelve (ok, mensaje). Tarda ~2 s: llamar desde un hilo."""
        self.cerrar()
        if serial is None:
            return False, 'pyserial no está instalado (pip install pyserial).'
        try:
            ser = serial.Serial(puerto, baudios, timeout=1)
            time.sleep(2)  # la placa se reinicia al abrir el puerto
            self.ser = ser
            self.puerto = puerto
            print(f'[Arduino] Conectado en {puerto}')
            return True, f'Conectado en {puerto}'
        except Exception as e:
            print(f'[Arduino] No se pudo conectar en {puerto} ({e}).')
            return False, f'No se pudo conectar en {puerto}: {e}'

    @property
    def conectado(self):
        return self.ser is not None

    def enviar(self, dato: bytes):
        if self.ser is None:
            return
        try:
            self.ser.write(dato)
        except Exception as e:
            print(f'[Arduino] Se perdió la conexión ({e}).')
            self.cerrar()

    def cerrar(self):
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = None
        self.puerto = None


# ---------------------------------- VOZ ----------------------------------
_lock_voz = threading.Lock()


def hablar(texto):
    """Reproduce el texto por voz en un hilo aparte, para no congelar la interfaz."""
    if pyttsx3 is None:
        return

    def _run():
        if not _lock_voz.acquire(blocking=False):
            return
        try:
            engine = pyttsx3.init()
            for v in engine.getProperty('voices'):
                info = (v.name + ' ' + v.id).lower()
                if 'spanish' in info or 'español' in info or 'es-' in info \
                        or 'es_' in info or 'sabina' in info or 'helena' in info:
                    engine.setProperty('voice', v.id)
                    break
            engine.setProperty('rate', 150)
            engine.say(texto)
            engine.runAndWait()
            engine.stop()
        except Exception as e:
            print(f'[Voz] Error al reproducir audio: {e}')
        finally:
            _lock_voz.release()

    threading.Thread(target=_run, daemon=True).start()


def pitido(frecuencia, duracion_ms):
    """Pitido en un hilo aparte (solo Windows)."""
    if winsound is None:
        return
    threading.Thread(target=lambda: winsound.Beep(frecuencia, duracion_ms),
                     daemon=True).start()


# ------------------------------ APLICACIÓN -------------------------------
class AppCajaFuerte:
    BLOQUEADO, ESCANEANDO, ABIERTA = 'bloqueado', 'escaneando', 'abierta'

    def __init__(self, root, image_paths, face_recognizer, face_classif):
        self.root = root
        self.image_paths = image_paths
        self.face_recognizer = face_recognizer
        self.face_classif = face_classif

        self.arduino = Arduino()
        self._hilo_conexion = None
        self._resultado_conexion = None
        self._mapa_puertos = {}
        self._tick = 0

        self.cap = None
        self.estado = self.BLOQUEADO
        self.intentos = 0
        self.bloqueado_hasta = 0

        # Control del reconocimiento
        self.nombre_candidato = None
        self.contador = 0
        self.t_inicio_scan = 0
        self.t_cierre = 0
        self.ultimo_segundo = None
        self.nombre_abierto = ''
        self.imagen_tk = None

        root.title('Caja fuerte - Reconocimiento facial')
        root.resizable(False, False)
        root.protocol('WM_DELETE_WINDOW', self.salir)

        self._construir_conexion()
        self._construir_login()
        self._construir_camara()
        self.mostrar_conexion()

    # ------------------------- construcción de UI -------------------------
    def _construir_login(self):
        self.frame_login = ttk.Frame(self.root, padding=40)

        ttk.Label(self.frame_login, text='🔒 Caja fuerte',
                  font=('Segoe UI', 22, 'bold')).grid(row=0, column=0, pady=(0, 5))
        self.lbl_login_info = ttk.Label(
            self.frame_login,
            text='Ingresa la contraseña para activar la cámara',
            font=('Segoe UI', 11))
        self.lbl_login_info.grid(row=1, column=0, pady=(0, 15))

        self.var_pass = tk.StringVar()
        self.entrada = ttk.Entry(self.frame_login, textvariable=self.var_pass,
                                 show='*', width=30, font=('Segoe UI', 12))
        self.entrada.grid(row=2, column=0, pady=5)

        self.var_ver = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            self.frame_login, text='Mostrar contraseña', variable=self.var_ver,
            command=lambda: self.entrada.config(show='' if self.var_ver.get() else '*')
        ).grid(row=3, column=0, sticky='w')

        self.lbl_error = ttk.Label(self.frame_login, text='', foreground='red')
        self.lbl_error.grid(row=4, column=0, pady=5)

        self.btn_ingresar = ttk.Button(self.frame_login, text='Ingresar',
                                       command=self.verificar_contrasena)
        self.btn_ingresar.grid(row=5, column=0, pady=(10, 0), ipadx=20, ipady=4)
        self.lbl_login_arduino = tk.Label(self.frame_login, text='', font=('Segoe UI', 9))
        self.lbl_login_arduino.grid(row=6, column=0, pady=(18, 0))
        ttk.Button(self.frame_login, text='⚙ Cambiar conexión Arduino',
                   command=self.mostrar_conexion).grid(row=7, column=0, pady=(4, 0))
        self.root.bind('<Return>', self.verificar_contrasena)

    def _construir_camara(self):
        self.frame_cam = ttk.Frame(self.root, padding=10)

        self.lbl_estado = tk.Label(self.frame_cam, text='', font=('Segoe UI', 14, 'bold'),
                                   fg='#444444')
        self.lbl_estado.grid(row=0, column=0, pady=(0, 6))

        self.lbl_video = tk.Label(self.frame_cam, bg='black',
                                  width=ANCHO_VIDEO, height=ALTO_VIDEO)
        self.lbl_video.grid(row=1, column=0)

        self.lbl_cuenta = tk.Label(self.frame_cam, text='', font=('Consolas', 44, 'bold'))
        self.lbl_cuenta.grid(row=2, column=0, pady=(8, 0))

        self.barra = ttk.Progressbar(self.frame_cam, length=ANCHO_VIDEO,
                                     maximum=SEGUNDOS_APERTURA)
        self.barra.grid(row=3, column=0, pady=(4, 8))

        self.lbl_arduino = tk.Label(self.frame_cam, text='', font=('Segoe UI', 9))
        self.lbl_arduino.grid(row=4, column=0, sticky='w')

        ttk.Button(self.frame_cam, text='Bloquear ahora',
                   command=lambda: self.bloquear('Caja bloqueada manualmente.')
                   ).grid(row=4, column=0, sticky='e')

    # ----------------------------- CONEXIÓN ARDUINO -----------------------
    def _construir_conexion(self):
        self.frame_conexion = ttk.Frame(self.root, padding=40)
        f = self.frame_conexion

        ttk.Label(f, text='🔌 Conexión con Arduino',
                  font=('Segoe UI', 20, 'bold')).grid(row=0, column=0, columnspan=2,
                                                      pady=(0, 5))
        ttk.Label(f, text='Selecciona el puerto de la placa y conéctate',
                  font=('Segoe UI', 11)).grid(row=1, column=0, columnspan=2, pady=(0, 15))

        self.var_puerto = tk.StringVar()
        self.combo_puertos = ttk.Combobox(f, textvariable=self.var_puerto,
                                          state='readonly', width=40)
        self.combo_puertos.grid(row=2, column=0, pady=5, sticky='we')
        ttk.Button(f, text='Actualizar', command=self._refrescar_puertos).grid(
            row=2, column=1, padx=(8, 0))

        self.btn_conectar = ttk.Button(f, text='Conectar', command=self._alternar_conexion)
        self.btn_conectar.grid(row=3, column=0, columnspan=2, pady=(10, 0),
                               ipadx=20, ipady=4)

        # Indicador de estado: punto de color + texto
        fila_estado = ttk.Frame(f)
        fila_estado.grid(row=4, column=0, columnspan=2, pady=(18, 0))
        self.lbl_punto = tk.Label(fila_estado, text='●', font=('Segoe UI', 16), fg='#c00000')
        self.lbl_punto.pack(side='left')
        self.lbl_conexion = tk.Label(fila_estado, text='Desconectado',
                                     font=('Segoe UI', 11, 'bold'), fg='#c00000')
        self.lbl_conexion.pack(side='left', padx=(6, 0))

        self.lbl_detalle = ttk.Label(f, text='', foreground='#555555', wraplength=420)
        self.lbl_detalle.grid(row=5, column=0, columnspan=2, pady=(4, 0))

        self.btn_continuar = ttk.Button(f, text='Continuar  ▶', command=self.mostrar_login,
                                        state='disabled')
        self.btn_continuar.grid(row=6, column=0, columnspan=2, pady=(18, 0),
                                ipadx=20, ipady=4)
        ttk.Button(f, text='Continuar sin Arduino', command=self.mostrar_login).grid(
            row=7, column=0, columnspan=2, pady=(6, 0))

        f.columnconfigure(0, weight=1)

    def mostrar_conexion(self):
        self.frame_login.pack_forget()
        self.frame_cam.pack_forget()
        self.frame_conexion.pack()
        self.estado = self.BLOQUEADO
        self._refrescar_puertos()
        self._actualizar_ui_conexion()
        self._centrar()

    def _refrescar_puertos(self):
        puertos = Arduino.listar_puertos()
        self._mapa_puertos = {f'{d} - {desc}': d for d, desc in puertos}
        valores = list(self._mapa_puertos.keys())
        self.combo_puertos['values'] = valores

        if not valores:
            self.var_puerto.set('')
            if serial is None:
                self.lbl_detalle.config(text='pyserial no está instalado: pip install pyserial')
            else:
                self.lbl_detalle.config(text='No se detectaron puertos. Conecta la placa y pulsa Actualizar.')
            return

        # Mantener la selección actual, o preferir el puerto configurado, o el primero
        if self.var_puerto.get() in valores:
            return
        preferido = next((v for v in valores if self._mapa_puertos[v] == PUERTO_ARDUINO),
                         valores[0])
        self.var_puerto.set(preferido)
        if not self.arduino.conectado:
            self.lbl_detalle.config(text='')

    def _alternar_conexion(self):
        # Si ya está conectado, este botón desconecta
        if self.arduino.conectado:
            self.arduino.cerrar()
            self._actualizar_ui_conexion()
            return

        puerto = self._mapa_puertos.get(self.var_puerto.get())
        if not puerto:
            self.lbl_detalle.config(text='Selecciona un puerto de la lista.')
            return

        self.btn_conectar.config(state='disabled')
        self.combo_puertos.config(state='disabled')
        self.lbl_punto.config(fg='#d97706')
        self.lbl_conexion.config(text=f'Conectando a {puerto}...', fg='#d97706')
        self.lbl_detalle.config(text='')
        self._resultado_conexion = None

        def _run():
            self._resultado_conexion = self.arduino.conectar(puerto, BAUDIOS)

        self._hilo_conexion = threading.Thread(target=_run, daemon=True)
        self._hilo_conexion.start()
        self.root.after(100, self._esperar_conexion)

    def _esperar_conexion(self):
        if self._hilo_conexion is not None and self._hilo_conexion.is_alive():
            self.root.after(100, self._esperar_conexion)
            return
        ok, mensaje = self._resultado_conexion or (False, 'Error desconocido.')
        self._hilo_conexion = None
        if ok:
            self.arduino.enviar(CMD_CERRAR)  # estado inicial garantizado: cerrada
        self._actualizar_ui_conexion(None if ok else mensaje)

    def _actualizar_ui_conexion(self, detalle=None):
        self.combo_puertos.config(state='readonly')
        if self.arduino.conectado:
            self.lbl_punto.config(fg='#1a7f37')
            self.lbl_conexion.config(text=f'Conectado ({self.arduino.puerto})', fg='#1a7f37')
            self.btn_conectar.config(text='Desconectar', state='normal')
            self.btn_continuar.config(state='normal')
            self.lbl_detalle.config(text='Arduino listo. Caja cerrada (LED rojo).')
        else:
            self.lbl_punto.config(fg='#c00000')
            self.lbl_conexion.config(text='Desconectado', fg='#c00000')
            self.btn_conectar.config(text='Conectar', state='normal')
            self.btn_continuar.config(state='disabled')
            if detalle:
                self.lbl_detalle.config(text=detalle)

    # ------------------------------- LOGIN --------------------------------
    def mostrar_login(self, mensaje=None):
        self.frame_cam.pack_forget()
        self.frame_conexion.pack_forget()
        self.frame_login.pack()
        self.estado = self.BLOQUEADO
        if self.arduino.conectado:
            self.lbl_login_arduino.config(
                text=f'● Arduino conectado ({self.arduino.puerto})', fg='#1a7f37')
        else:
            self.lbl_login_arduino.config(text='● Arduino desconectado', fg='#d97706')
        self.var_pass.set('')
        self.lbl_error.config(text='')
        if mensaje:
            self.lbl_login_info.config(text=mensaje)
        else:
            self.lbl_login_info.config(text='Ingresa la contraseña para activar la cámara')
        self.entrada.focus()
        self._centrar()

    def verificar_contrasena(self, event=None):
        if self.estado != self.BLOQUEADO or not self.frame_login.winfo_ismapped():
            return

        restante_bloqueo = self.bloqueado_hasta - time.time()
        if restante_bloqueo > 0:
            self.lbl_error.config(
                text=f'Bloqueado. Espera {math.ceil(restante_bloqueo)} s para reintentar.')
            return

        if hmac.compare_digest(self.var_pass.get().encode(), CONTRASENA.encode()):
            self.intentos = 0
            self.iniciar_camara()
            return

        self.intentos += 1
        restantes = MAX_INTENTOS - self.intentos
        self.var_pass.set('')
        if restantes <= 0:
            self.intentos = 0
            self.bloqueado_hasta = time.time() + SEGUNDOS_BLOQUEO
            self.lbl_error.config(
                text=f'Demasiados intentos. Bloqueado {SEGUNDOS_BLOQUEO} s.')
        else:
            self.lbl_error.config(
                text=f'Contraseña incorrecta. Intentos restantes: {restantes}')
        self.entrada.focus()

    # ------------------------------ CÁMARA --------------------------------
    def iniciar_camara(self):
        self.cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)
        if not self.cap.isOpened():
            self.cap = None
            messagebox.showerror('Error', 'No se pudo abrir la cámara.')
            return

        self.estado = self.ESCANEANDO
        self.nombre_candidato, self.contador = None, 0
        self.t_inicio_scan = time.time()
        self.ultimo_segundo = None

        self.frame_login.pack_forget()
        self.frame_cam.pack()
        self.lbl_cuenta.config(text='', fg='black')
        self.barra['value'] = 0
        self._actualizar_estado_arduino()
        self._centrar()
        self.bucle()

    def bucle(self):
        if self.cap is None or self.estado == self.BLOQUEADO:
            return

        ret, frame = self.cap.read()
        if not ret:
            self.bloquear('Se perdió la señal de la cámara.')
            return

        frame = cv2.resize(frame, (ANCHO_VIDEO, ALTO_VIDEO))

        # Refrescar el indicador del Arduino cada ~60 cuadros (detecta desconexiones)
        self._tick = (self._tick + 1) % 60
        if self._tick == 0:
            self._actualizar_estado_arduino()

        if self.estado == self.ESCANEANDO:
            if not self._procesar_escaneo(frame):
                return  # se bloqueó por tiempo; ya no hay que seguir el bucle
        elif self.estado == self.ABIERTA:
            if not self._procesar_apertura(frame):
                return  # se cerró la caja; ya no hay que seguir el bucle

        # Si el estado cambió a bloqueado durante este ciclo, no seguir
        if self.cap is None or self.estado == self.BLOQUEADO:
            return

        self._mostrar_frame(frame)
        self.root.after(10, self.bucle)

    def _procesar_escaneo(self, frame):
        """Devuelve False si se bloqueó la caja en este ciclo."""
        # Tiempo máximo de espera
        transcurrido = time.time() - self.t_inicio_scan
        if transcurrido > SEGUNDOS_ESPERA_ROSTRO:
            self.bloquear('Tiempo agotado sin reconocer a nadie. Ingresa la clave de nuevo.')
            return False

        self.lbl_estado.config(text='Mira a la cámara para ser reconocido...', fg='#444444')

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = self.face_classif.detectMultiScale(gray, 1.3, 5)

        if len(faces) == 0:
            self.nombre_candidato, self.contador = None, 0

        # El primero es la persona más cercana a la cámara
        faces = sorted(faces, key=lambda r: r[2] * r[3], reverse=True)

        for i, (x, y, w, h) in enumerate(faces):
            rostro = cv2.resize(gray[y:y + h, x:x + w], (150, 150),
                                interpolation=cv2.INTER_CUBIC)
            etiqueta, confianza = self.face_recognizer.predict(rostro)

            cv2.putText(frame, f'({etiqueta}, {confianza:.0f})', (x, y - 5),
                        1, 1.3, (255, 255, 0), 1, cv2.LINE_AA)

            reconocido = confianza < UMBRAL and 0 <= etiqueta < len(self.image_paths)

            if reconocido:
                nombre = self.image_paths[etiqueta]
                cv2.putText(frame, nombre, (x, y - 25), 2, 1.1, (0, 255, 0), 1, cv2.LINE_AA)
                cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 0), 2)
            else:
                nombre = None
                cv2.putText(frame, 'Desconocido', (x, y - 20), 2, 0.8, (0, 0, 255), 1,
                            cv2.LINE_AA)
                cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 0, 255), 2)

            # Solo la persona principal puede abrir la caja
            if i == 0:
                if nombre is not None and nombre == self.nombre_candidato:
                    self.contador += 1
                else:
                    self.nombre_candidato = nombre
                    self.contador = 1 if nombre is not None else 0

                if nombre is not None and self.contador >= FRAMES_CONFIRMACION:
                    self.abrir_caja(nombre)
                    return True

        # Tiempo restante de espera (esquina del video)
        restante = max(0, SEGUNDOS_ESPERA_ROSTRO - int(transcurrido))
        cv2.putText(frame, f'Bloqueo en {restante}s', (10, ALTO_VIDEO - 12),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (200, 200, 200), 1, cv2.LINE_AA)
        return True

    # ---------------------------- APERTURA / CIERRE -----------------------
    def abrir_caja(self, nombre):
        self.estado = self.ABIERTA
        self.nombre_abierto = nombre.replace('_', ' ')
        self.t_cierre = time.time() + SEGUNDOS_APERTURA
        self.ultimo_segundo = None

        self.arduino.enviar(CMD_ABRIR)  # LED azul ON, servo 90°
        print(f'Bienvenido {self.nombre_abierto} - caja abierta')
        hablar(f'Bienvenido {self.nombre_abierto}')
        pitido(1200, 500)

        self.lbl_estado.config(text=f'🔓 ACCESO CONCEDIDO - {self.nombre_abierto}',
                               fg='#1a7f37')
        self._actualizar_estado_arduino()

    def _procesar_apertura(self, frame):
        """Devuelve False si la caja se cerró en este ciclo."""
        restante_exacto = self.t_cierre - time.time()
        if restante_exacto <= 0:
            self.bloquear('Caja cerrada. Ingresa la clave y vuelve a ser reconocido.')
            return False

        segundo = math.ceil(restante_exacto)
        color_tk = '#1a7f37' if segundo > 3 else '#d00000'
        color_bgr = (0, 160, 0) if segundo > 3 else (0, 0, 220)

        if segundo != self.ultimo_segundo:
            self.ultimo_segundo = segundo
            self.lbl_cuenta.config(text=f'La caja se cierra en {segundo:02d} s', fg=color_tk,
                                   font=('Consolas', 30, 'bold'))
            pitido(900 if segundo > 3 else 1500, 120)

        self.barra['value'] = SEGUNDOS_APERTURA - restante_exacto

        # Marco delgado alrededor del video
        cv2.rectangle(frame, (0, 0), (ANCHO_VIDEO - 1, ALTO_VIDEO - 1), color_bgr, 4)

        # Etiqueta en la esquina superior izquierda
        cv2.putText(frame, 'CAJA ABIERTA', (15, 38),
                    cv2.FONT_HERSHEY_DUPLEX, 0.9, (0, 0, 0), 5, cv2.LINE_AA)
        cv2.putText(frame, 'CAJA ABIERTA', (15, 38),
                    cv2.FONT_HERSHEY_DUPLEX, 0.9, color_bgr, 2, cv2.LINE_AA)

        # Cuenta regresiva pequeña en la esquina superior derecha
        texto = str(segundo)
        x1, y1, x2, y2 = ANCHO_VIDEO - 85, 15, ANCHO_VIDEO - 15, 75
        cv2.rectangle(frame, (x1, y1), (x2, y2), (30, 30, 30), -1)
        cv2.rectangle(frame, (x1, y1), (x2, y2), color_bgr, 2)
        (tw, th), _ = cv2.getTextSize(texto, cv2.FONT_HERSHEY_DUPLEX, 1.6, 3)
        cv2.putText(frame, texto,
                    (x1 + ((x2 - x1) - tw) // 2, y1 + ((y2 - y1) + th) // 2),
                    cv2.FONT_HERSHEY_DUPLEX, 1.6, color_bgr, 3, cv2.LINE_AA)
        return True

    def bloquear(self, mensaje):
        """Cierra la caja (servo a 0°, LED rojo), apaga la cámara y pide la clave otra vez."""
        self.arduino.enviar(CMD_CERRAR)
        if self.cap is not None:
            self.cap.release()
            self.cap = None
        if self.estado == self.ABIERTA:
            pitido(500, 600)
            hablar('Caja cerrada')
        self.estado = self.BLOQUEADO
        self.lbl_video.config(image='')
        self.imagen_tk = None
        self.nombre_candidato, self.contador = None, 0
        self.mostrar_login(mensaje)

    # ------------------------------ UTILIDADES ----------------------------
    def _mostrar_frame(self, frame):
        # PPM: formato que Tk entiende sin necesidad de Pillow
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        h, w = rgb.shape[:2]
        datos = f'P6 {w} {h} 255\n'.encode() + rgb.tobytes()
        self.imagen_tk = tk.PhotoImage(data=datos, format='PPM')
        self.lbl_video.config(image=self.imagen_tk, width=w, height=h)

    def _actualizar_estado_arduino(self):
        if self.arduino.conectado:
            self.lbl_arduino.config(text=f'Arduino: conectado ({self.arduino.puerto})',
                                    fg='#1a7f37')
        else:
            self.lbl_arduino.config(text='Arduino: desconectado', fg='#d97706')

    def _centrar(self):
        self.root.update_idletasks()
        x = (self.root.winfo_screenwidth() - self.root.winfo_width()) // 2
        y = (self.root.winfo_screenheight() - self.root.winfo_height()) // 3
        self.root.geometry(f'+{max(x, 0)}+{max(y, 0)}')

    def salir(self):
        self.arduino.enviar(CMD_CERRAR)  # nunca dejar la caja abierta al salir
        if self.cap is not None:
            self.cap.release()
            self.cap = None
        self.arduino.cerrar()
        self.root.destroy()


# ---------------------------------- MAIN ---------------------------------
def main():
    root = tk.Tk()

    # Para reconocer caras hace falta la librería "contrib"
    if not hasattr(cv2, 'face'):
        messagebox.showerror(
            'Error',
            'Falta la librería correcta de OpenCV.\n\n'
            'En la terminal ejecuta:\n'
            'python -m pip uninstall opencv-python opencv-contrib-python '
            'opencv-python-headless -y\n'
            'python -m pip install opencv-contrib-python')
        root.destroy()
        return

    if not os.path.isfile(MODELO_PATH) or not os.path.isfile(ETIQUETAS_PATH):
        messagebox.showerror(
            'Error',
            'No se encontró el modelo entrenado.\n\n'
            'Corre primero EntrenandoR.py (después de capturar rostros con '
            'capture_rostros.py).')
        root.destroy()
        return

    with open(ETIQUETAS_PATH, encoding='utf-8') as f:
        image_paths = [linea.strip() for linea in f if linea.strip()]
    print('Personas registradas =', image_paths)

    face_classif, error = cargar_clasificador()
    if face_classif is None:
        messagebox.showerror('Error', error)
        root.destroy()
        return

    face_recognizer = cv2.face.LBPHFaceRecognizer_create()
    face_recognizer.read(MODELO_PATH)

    AppCajaFuerte(root, image_paths, face_recognizer, face_classif)
    root.mainloop()


if __name__ == '__main__':
    main()
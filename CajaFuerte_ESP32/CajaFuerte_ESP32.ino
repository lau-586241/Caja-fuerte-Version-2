#include <ESP32Servo.h>

Servo servo1;

const int servoPin1 = 26;   // Servomotor
const int led_a = 25;       // LED azul  (caja ABIERTA)
const int led_r = 17;       // LED rojo  (caja CERRADA)

const int ANGULO_CERRADA = 0;   // posición inicial
const int ANGULO_ABIERTA = 90;  // caja abierta

void cerrarCaja() {
  servo1.write(ANGULO_CERRADA);
  digitalWrite(led_a, LOW);
  digitalWrite(led_r, HIGH);
}

void abrirCaja() {
  servo1.write(ANGULO_ABIERTA);
  digitalWrite(led_a, HIGH);
  digitalWrite(led_r, LOW);
}

void setup() {
  Serial.begin(9600);

  pinMode(led_a, OUTPUT);   // faltaba configurar los LEDs como salida
  pinMode(led_r, OUTPUT);

  servo1.attach(servoPin1);
  cerrarCaja();             // arranca cerrada: servo a 0° y LED rojo
}

void loop() {
  // Sin delay(): el cierre a los 10 s lo ordena Python con el comando 'A'
  if (Serial.available() > 0) {
    char option = Serial.read();

    if (option == 'B') {        // reconocido -> abrir
      abrirCaja();
    } else if (option == 'A') { // cerrar
      cerrarCaja();
    }
  }
}

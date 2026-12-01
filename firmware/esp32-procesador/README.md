# ESP32 procesador de SIGMA VIAL

## Presentación por Wi-Fi

1. Alimenta por USB el ESP32 que tiene grabado el entorno `presentacion`. Al arrancar crea la red **SIGMA-VIAL-Prueba-cf98**. La compilación y la carga solo se necesitan para instalar o actualizar el firmware.
2. Conecta el PC a esa red desde Windows. Si el perfil ya está guardado, ejecuta `netsh wlan connect name="SIGMA-VIAL-Prueba-cf98" interface="Wi-Fi"`. En otro PC, usa la clave privada de `include/ap_local.h`.
3. Desde la raíz del repositorio, abre el simulador con `.\.venv\Scripts\python.exe -m sigma_vial`. Pulsa **Conectar al ESP32** en la cabecera. La dirección inicial es `192.168.4.1:5050`. **ESP32 conectado** confirma el PONG. Para usar otra IP, pulsa **Cambiar dirección** en **Procesador ESP32**, escribe la IP y pulsa Intro. La última IP confirmada queda guardada en el PC. El monitor USB a 115200 baudios permite consultar el anuncio `LISTEN IP=192.168.4.1 TCP=5050`. El panel confirma el enlace cuando recibe `PONG`.
4. Pulsa **Iniciar**. Cada segundo de reloj, el panel toma los cuatro conteos de vehículos detenidos dentro de las zonas de detección. Si hay una petición pendiente, espera a la siguiente oportunidad. El panel indica cuándo la placa confirma el enlace y muestra cuántos vehículos esperan en cada acceso. **Consultar vehículos en espera** solicita un conteo inmediato. **Ver mensajes técnicos** permite consultar la petición y la respuesta originales.
5. Para mostrar una fila EO, desactiva la generación automática, agrega cinco vehículos en Norte y comienza la simulación. Agrega doce en Oriente y ocho en Occidente durante el verde de Norte. Observa el resultado cuando lleguen a la zona de detección. Para NS, pulsa **Reiniciar** e invierte los ejes. **Pausar** conserva la lectura marcada como pausada. **Reiniciar** descarta la sesión anterior.
6. Si se pierde el enlace aparece **Sin conexión**. La simulación continúa. Con el PC de vuelta en la red de la placa, el panel reintenta la conexión y exige un nuevo PONG y una nueva respuesta de tráfico para indicar **Datos actuales**. Para reintentar desde la cabecera, pulsa **Reintentar**. Al terminar, pulsa **ESP32 conectado** para desconectar y devuelve el PC a su red con `netsh wlan connect name="Estudiantes-CEIPA" interface="Wi-Fi"`. Deja el entorno de presentación en la placa.

Capturas del panel con tráfico generado desde la interfaz: [Oriente–Occidente](../../docs/esp32-trafico-eo.png) y [Norte–Sur](../../docs/esp32-trafico-ns.png).

## Protocolo y fuente de demanda

El PC abre una conexión TCP IPv4 al puerto 5050 del ESP32. Envía una orden ASCII por línea, de hasta 64 bytes más LF o CRLF. La placa responde con una línea. `PING` recibe `PONG`. La orden `TRAFICO N S E O` lleva exactamente cuatro enteros decimales entre 0 y 9999 inclusive, en orden Norte, Sur, Oriente y Occidente, separados por espacios o tabuladores. Un error devuelve `ERROR` y el motivo. La siguiente línea inicia otra petición.

| PC envía | ESP32 responde |
| --- | --- |
| `TRAFICO 0 0 5 3` | `OK NS=0 EO=8 TOTAL=8 MAYOR=EO` |
| `TRAFICO 5 3 0 0` | `OK NS=8 EO=0 TOTAL=8 MAYOR=NS` |

El procesador suma los dos ejes, calcula el total y compara la demanda. Los otros resultados posibles son `EMPATE` y `SIN_DEMANDA` (total cero). El simulador conserva el control de los semáforos.

Por defecto las cuatro filas provienen de `Simulation.observations()`. Al activar y calibrar la cámara USB de Norte, el PC sustituye solo el primer conteo de `TRAFICO` y usa el eje indicado por esta placa como prioridad para el semáforo simulado. Sur, Oriente y Occidente conservan sus observaciones. Una lectura óptica válida de cero significa fila vacía. Si falta una lectura reciente se recupera el modo simulado.

## Instalación y diagnóstico

El entorno de campus `esp32dev` anuncia `sigma-procesador.local` al obtener su IP. Las cámaras con perfiles `ceipa_*` usan ese nombre para enviar sus imágenes al puerto 5051. SIGMA VIAL también puede consultar el procesador por USB. La Central recibe el video directamente de cada cámara.

Abre esta carpeta en VS Code con PlatformIO. Para preparar el entorno de presentación en otro equipo, proporciona el archivo privado `include/ap_local.h` con las macros de texto `SIGMA_AP_SSID` y `SIGMA_AP_PASSWORD`. El entorno alternativo `esp32dev` usa DHCP en Estudiantes-CEIPA y toma la contraseña de la macro `SIGMA_WIFI_PASSWORD` en `include/wifi_local.h`. Git ignora ambos archivos.

Desde esta carpeta, con el monitor cerrado y el ESP32 identificado en COM3, estos comandos compilan e instalan el firmware de presentación:

```powershell
$pio = "$env:USERPROFILE\.platformio\penv\Scripts"
& "$pio\pio.exe" run -e presentacion
& "$pio\pio.exe" run -e presentacion -t upload --upload-port COM3
```

El protocolo también está disponible por USB (115200, 8N1). Para probarlo ejecuta `& "$pio\python.exe" .\demo.py --port COM3`. Con el panel desconectado, la orden serie `TEST TCP` comprueba la escucha mediante loopback en la propia placa.

## Flujo de cuatro cámaras con un procesador

El ESP32 procesador es el único que procesa las imágenes y calcula las cuatro colas. Cada cámara captura QVGA y envía una imagen JPEG por Wi-Fi al punto de acceso del procesador, TCP puerto `5051`, cada 1,6 segundos, con los accesos escalonados para evitar colisiones. El paquete binario contiene `SVI1`, el número de acceso (0 Norte, 1 Sur, 2 Oriente, 3 Occidente), ancho uint16 little-endian, alto uint16 little-endian, longitud JPEG uint32 little-endian y los bytes JPEG. El procesador las reduce a 80 × 60 y estima ocupación en dos líneas de muestra por imagen. La Central puede mostrar el video por Wi-Fi o por USB. El panel consulta los conteos al procesador por USB.

En PlatformIO, abre `firmware/esp32-camara` y carga a cada Freenove el entorno que corresponde a su acceso: `presentacion_norte`, `presentacion_sur`, `presentacion_oriente` o `presentacion_occidente`. Confirma el COM de cada cámara antes de cargar; COM3 pertenece al procesador. La red y su clave se configuran localmente en `firmware/esp32-procesador/include/ap_local.h`, excluido de Git. El punto de acceso admite cinco clientes para conectar las cuatro cámaras y el PC.

Conecta el procesador por USB al PC. Para ver las cámaras alimentadas desde el enchufe, sigue la [guía de direcciones por acceso](../esp32-camara/README.md#cámaras-alimentadas-desde-el-enchufe). Abre SIGMA VIAL y conecta al puerto USB del procesador. Activa **Procesar imágenes de las cuatro cámaras en el ESP32** en el panel del procesador. Cuando las vistas estén estables y las vías vacías, usa **Calibrar cámaras con las vías vacías**. Cada cámara envía una imagen cada 1,6 segundos; el panel solicita `CAMARAS` y solo muestra una lectura vigente cuando el procesador ha recibido fotogramas recientes de las cuatro. `CALIBRAR` pide una referencia vacía nueva. Si el modo está desactivado, se conserva el flujo de conteos simulados `TRAFICO N S E O`.

La estimación actual reduce cada fotograma a 80 × 60 y compara dos líneas verticales de muestra por acceso contra el fondo vacío. La cámara debe permanecer fija y mostrar la vía de forma que esas líneas crucen ambos carriles. Esto es una base de procesamiento en la placa, no un detector universal: una futura mejora debe calibrar la perspectiva y seguir vehículos con un modelo visual adecuado al encuadre.

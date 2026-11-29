# Ensayo de reinicio controlado del worker en staging (`S3-89`)

## Objetivo y alcance

Procedimiento para detener y reanudar únicamente `scientific-worker` en
`staging`, cuando no hay trabajo activo ni pendiente, y comprobar que acepta y
procesa una tarea de prueba. No interrumpe ni reinicia los demás servicios.

El worker de este procedimiento consume `scientific:tasks` en Redis. La tarea
de prueba `measurement-summary` se encola desde Satellite. No confundir este
flujo con `/api/v1/executions`, que no utiliza este worker ni esta cola.

## Prerrequisitos

- Acceso operativo al host/contexto Docker de **staging** y autorización para
  detener el worker. Este repositorio declara el override `compose.staging.yaml`
  y sus servicios, pero no declara un proveedor remoto, URL de staging,
  credenciales ni un mecanismo de acceso al host. Ejecutar los comandos en el
  host/contexto Docker que el equipo haya confirmado como staging; no asumir
  que `localhost` en una estación de trabajo apunta al staging remoto.
- Repositorio y archivos `compose.yaml` y `compose.staging.yaml` disponibles
  desde la raíz en ese host, Docker Compose operativo, y Redis, Satellite y
  `scientific-worker` iniciados.
- Confirmar que el servicio está configurado como staging y registrar su
  `APP_VERSION`. En Compose, staging establece `ENVIRONMENT=staging` y usa
  `APP_VERSION=${APP_VERSION:-staging-local}`. Si el host usa otro mecanismo
  de despliegue, detenerse y seguir el procedimiento aprobado para ese
  mecanismo; no sustituirlo por comandos de Compose ejecutados localmente.
- Coordinar una pausa temporal de los productores de tareas hacia Satellite
  durante la comprobación de reposo y el reinicio. El repositorio no incluye
  una función de pausa/drenaje de productores.
- Mantener una terminal PowerShell en la raíz del repositorio. Los comandos
  siguientes cargan ambos archivos Compose, porque `scientific-worker` solo se
  define en `compose.staging.yaml`.

Confirme el contexto Docker seleccionado antes de continuar:

```powershell
docker context show
docker compose -f compose.yaml -f compose.staging.yaml ps
$workerId = docker compose -f compose.yaml -f compose.staging.yaml ps -q scientific-worker
if (-not $workerId) { throw "No se encontró el contenedor scientific-worker en este contexto." }
docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' $workerId |
  Select-String -Pattern '^ENVIRONMENT=staging$|^APP_VERSION='
```

Verifique que el contexto sea el de staging, que `scientific-worker` esté
`Up (healthy)` y que la salida de inspección muestre `ENVIRONMENT=staging`.
`healthy` comprueba conectividad con Redis mediante `PING`; la escucha real de
la cola se confirma también en logs. Si no se puede confirmar el entorno,
aborte. No continúe con producción.

## Paso 1 — Confirmar ausencia de carga activa

1. Pause las solicitudes/procesos productores acordados para que no se
   encolen tareas nuevas durante el ensayo. No hay endpoint del worker para
   consultar el número de tareas activas ni endpoint de drenaje.
2. Compruebe cuántas tareas siguen pendientes en la lista real que consume el
   worker:

   ```powershell
   docker compose -f compose.yaml -f compose.staging.yaml exec -T redis redis-cli LLEN scientific:tasks
   ```

   El resultado debe ser `0`. Si es mayor que cero, **no detenga el worker**:
   mantenga los productores pausados, espere el consumo y vuelva a consultar.
   Aborte la ventana si la cola no se vacía o si no se puede confirmar que los
   productores están pausados.
3. Revise las retiradas y resultados recientes:

   ```powershell
   docker compose -f compose.yaml -f compose.staging.yaml logs --since=15m scientific-worker
   ```

   Por cada `Tarea retirada de la cola 'scientific:tasks'.` debe aparecer a
   continuación una finalización `Tarea completada | task_id=...` o el aviso
   `Tarea descartada por formato inválido`. El worker procesa una tarea a la
   vez. Si la retirada más reciente no tiene su resultado/aviso, espere y
   vuelva a revisar logs y `LLEN`; no fuerce el apagado.

Solo avance cuando los productores sigan pausados, `LLEN` sea `0` y no haya una
tarea retirada sin resultado/aviso. La respuesta `queued` de Satellite solo
confirma que Redis aceptó el mensaje, no que el worker lo procesó.

## Paso 2 — Detener el worker de forma controlada

Detenga solo el servicio worker y deje tiempo para el `BRPOP` de hasta cinco
segundos y el cierre:

```powershell
docker compose -f compose.yaml -f compose.staging.yaml stop --timeout 15 scientific-worker
docker compose -f compose.yaml -f compose.staging.yaml ps -a scientific-worker
docker inspect --format '{{.State.Status}} | exit={{.State.ExitCode}} | finished={{.State.FinishedAt}}' $workerId
```

Docker envía `SIGTERM`. El handler del worker registra `Señal de apagado
recibida` y termina el bucle al salir de la espera bloqueante; al estar en
reposo, se espera un contenedor detenido (`exited`) con código de salida `0`.
Si no termina dentro del plazo o el código no es `0`, registre el estado y los
logs, no continúe con el ensayo normal y pase a contingencia.

## Paso 3 — Reanudar y verificar el arranque

Inicie únicamente el contenedor detenido:

```powershell
docker compose -f compose.yaml -f compose.staging.yaml start scientific-worker
docker compose -f compose.yaml -f compose.staging.yaml ps scientific-worker
docker compose -f compose.yaml -f compose.staging.yaml logs --since=2m scientific-worker
```

Espere `Up (healthy)` y el log
`Worker conectado a Redis y escuchando cola 'scientific:tasks'`. El healthcheck
por sí solo solo valida el `PING` de Redis; si no aparece el mensaje de escucha
o aparecen errores de conexión/inicialización, no considere el worker listo.

## Paso 4 — Enviar y comprobar una tarea de prueba

Con Satellite saludable y el puerto `8002` publicado por `compose.yaml`, envíe
una tarea mínima válida desde PowerShell:

```powershell
$satelliteHealth = Invoke-RestMethod http://localhost:8002/health
if ($satelliteHealth.status -ne "ok") { throw "Satellite no está saludable." }

$response = Invoke-RestMethod `
  -Uri http://localhost:8002/tasks/measurement-summary `
  -Method Post `
  -ContentType "application/json" `
  -Body '{"measurements":[1.0,2.0,3.0]}'

if ($response.status -ne "queued" -or -not $response.task_id) {
  throw "Satellite no confirmó la tarea de prueba: $($response | ConvertTo-Json -Compress)"
}
$taskId = $response.task_id
$deadline = (Get-Date).AddSeconds(60)
$completed = $null
do {
  $workerLogs = docker compose -f compose.yaml -f compose.staging.yaml logs --since=2m scientific-worker
  if ($LASTEXITCODE -ne 0) { throw "No se pudieron consultar los logs del worker." }
  $completed = $workerLogs | Select-String -SimpleMatch "Tarea completada | task_id=$taskId"
  if (-not $completed) { Start-Sleep -Seconds 2 }
} while (-not $completed -and (Get-Date) -lt $deadline)

if (-not $completed) { throw "La tarea $taskId no se completó dentro de 60 segundos." }
$completed
```

La respuesta debe tener `status: queued` y un `task_id`. El log de finalización
debe incluir ese mismo ID, `count=3`, `min=1.0000`, `max=3.0000` y `mean=2.0000`.
Esto verifica que el mensaje se encoló y que el worker reanudado lo retiró y
procesó. No existe un endpoint que consulte un historial o estado final de esta
tarea; el registro de finalización del worker es la comprobación disponible.

Una vez guardada la evidencia, reanude la producción que se pausó.

## Éxito, fallo y contingencia

El ensayo es exitoso si se confirmó `staging`, no había tareas pendientes ni
procesamiento sin resultado antes del corte, el worker terminó con salida `0`,
volvió a `Up (healthy)` y escuchando la cola, y el `task_id` de prueba aparece
completado con las métricas esperadas.

Si el worker no inicia, no vuelve a escuchar o no completa la prueba:

1. No envíe repetidamente la prueba ni borre la cola. Esta cola no tiene
   historial persistente ni reintento automático, y repetir solicitudes puede
   crear tareas duplicadas.
2. Mantenga pausados los productores y recopile `docker compose ... ps`,
   `docker compose ... logs --since=15m scientific-worker`,
   `docker compose ... logs --since=15m redis` y el resultado de
   `docker compose ... exec -T redis redis-cli LLEN scientific:tasks`.
3. Compruebe que Redis esté saludable y que el worker conserve el mismo
   `REDIS_URL=redis://redis:6379/0`. Si el worker está detenido y la causa fue
   corregida, reanúdelo con el `start scientific-worker` del paso 3; no
   reinicie Redis ni todo el stack como parte de este ensayo.
4. Si el servicio no se recupera, detenga el ensayo, escale al responsable de
   staging y registre el estado. No dé por exitosa la corrida ni reanude
   productores hasta confirmar el estado de la cola y la recuperación.

## Registro de evidencia de la corrida

Esta plantilla queda pendiente de una ejecución real en staging. No representa
evidencia de que el reinicio remoto se haya ejecutado en esta tarea.

| Campo | Registro |
| --- | --- |
| Fecha/hora y zona horaria | |
| Responsable | |
| Entorno/contexto Docker confirmado como `staging` | |
| `APP_VERSION` / commit desplegado | |
| Estado previo (`LLEN` y comprobación de tarea activa) | |
| Hora de detención / salida del contenedor | |
| Hora de reanudación / estado saludable y log de escucha | |
| `task_id` de prueba | |
| Resultado y métricas del log | |
| Resultado final (`éxito` / `fallo`) y referencia a logs | |

## Validación técnica local de esta tarea

La prueba automatizada `apps/scientific/tests/test_worker.py` verifica que el
bucle acepta una señal de apagado mientras está sin tareas y que una nueva
instancia del bucle puede retirar y completar una tarea de prueba después de
reanudar. Esta prueba local no equivale a ejecutar el procedimiento en staging
remoto ni constituye evidencia de esa corrida.

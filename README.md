# Universal Manager Network - Plano de Control (Cloud Control Plane)

El **Manager** es el plano de control centralizado de **Universal Manager Network**. Proporciona una interfaz unificada y API REST para orquestar, monitorear y consultar de manera federada los módulos de logs on-premise desplegados en las sedes de los clientes (**Fortinet FortiGate**, **WatchGuard Firebox**, etc.).

---

## 🚀 Arquitectura y Componentes del Manager

1. **`universal_manager_web` (Puerto 8000):**
   * Backend desarrollado en **FastAPI** + interfaz Web responsiva (Tailwind CSS, Alpine.js, Dark Mode).
   * **Dashboard Global:** KPIs consolidados, estado en vivo de cada sede, total de logs procesados en ClickHouse local.
   * **Inventario de Sitios:** Registro de sedes, verificación de conectividad (`ping`), endpoints locales y modos de conexión.
   * **Visor Federado de Logs:** Consulta transparente y en tiempo real hacia los sitios on-premise sin centralizar el almacenamiento bruto.
   * **Gestor de Tokens de Enrolamiento:** Generación y validación de credenciales para auto-registro de nuevos módulos.
2. **`universal_manager_db` (PostgreSQL 16):**
   * Persistencia de sitios, tokens de despliegue, usuarios y auditoría.
3. **`universal_manager_tunnel` (Puerto 8002):**
   * Servidor **Chisel** para recibir túneles inversos salientes autenticados desde los *Site Gateways* on-premise (Zero-Inbound / sin abrir puertos en el cliente).

---

## ⚡ Instalación Rápida en 1 Comando (Linux / Servidor)

```bash
curl -sSL https://raw.githubusercontent.com/VREINAO/universal_manager/main/install.sh | bash
```

---

## ⚡ Despliegue Local en Docker Desktop

Para levantar el Manager localmente:

```bash
cd manager
docker compose up -d
```

### URLs de Acceso:
* **Dashboard Universal Manager:** `http://localhost:8000`
* **API Health Check:** `http://localhost:8000/health`
* **Chisel Tunnel Hub:** `localhost:8002`

---

## 🔗 Conexión con los Módulos On-Premise

En tu máquina local (Docker Desktop), los módulos se ejecutan en los siguientes puertos:
* **Módulo Fortinet:** `http://localhost:8090` (contenedor `universal_fortigate_web:8080`)
* **Módulo WatchGuard:** `http://localhost:8091` (contenedor `universal_watchguard_web:8080`)

El Manager viene pre-configurado en `db/init.sql` con los sitios de prueba apuntando a estos contenedores en la red Docker compartida (`universal_network` y `watchguard_network`).

---

## 🧪 Pruebas Rápidas

1. Inicia Docker Desktop si no está en ejecución.
2. Levanta los módulos on-premise y el manager:
   ```bash
   # En una terminal para Fortinet:
   cd modulo_syslog_fortigate && docker compose up -d

   # En otra terminal para WatchGuard:
   cd modulo_syslog_watchguard && docker compose up -d

   # En otra terminal para el Manager:
   cd manager && docker compose up -d
   ```
3. Abre `http://localhost:8000` en tu navegador.
4. Pulsa **"Verificar Conexiones"** en el Dashboard para ver el estado Online y el conteo de logs de cada sitio.
5. Ve a **"Visor Federado de Logs"** (`http://localhost:8000/logs`) para consultar eventos de Fortinet y WatchGuard de forma consolidada.

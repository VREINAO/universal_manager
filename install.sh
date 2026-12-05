#!/usr/bin/env bash
# ==============================================================================
# Universal Manager Network - Instalador Rápido de 1 Línea
# Componente: Plano de Control (universal_manager)
# ==============================================================================

set -e

# Colores para la salida en consola
RED='\033[0;31m'
GREEN='\033[0;32m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
YELLOW='\033[1;33m'
BOLD='\033[1m'
NC='\033[0m' # Sin Color

GITHUB_REPO="VREINAO/universal_manager"
GITHUB_BRANCH="main"
RAW_BASE="https://raw.githubusercontent.com/${GITHUB_REPO}/${GITHUB_BRANCH}"

echo -e "${CYAN}${BOLD}"
cat << "EOF"
  _   _       _                          _   __  __                                   
 | | | |_ __ (_)_   _____ _ __ ___  __ _| | |  \/  | __ _ _ __   __ _  __ _  ___ _ __ 
 | | | | '_ \| \ \ / / _ \ '__/ __|/ _` | | | |\/| |/ _` | '_ \ / _` |/ _` |/ _ \ '__|
 | |_| | | | | |\ V /  __/ |  \__ \ (_| | | | |  | | (_| | | | | (_| | (_| |  __/ |   
  \___/|_| |_|_| \_/ \___|_|  |___/\__,_|_| |_|  |_|\__,_|_| |_|\__,_|\__, |\___|_|   
                                                                      |___/           
                  [ Plano de Control Centralizado v1.0 ]
EOF
echo -e "${NC}"

echo -e "${BLUE}[*] Iniciando proceso de instalación automatizada...${NC}"

# 1. Comprobación de permisos y directorio destino
if [ "$EUID" -eq 0 ]; then
    INSTALL_DIR="/opt/universal_manager"
else
    INSTALL_DIR="${HOME}/universal_manager"
fi

echo -e "${BLUE}[*] Directorio de instalación:${NC} ${BOLD}${INSTALL_DIR}${NC}"
mkdir -p "${INSTALL_DIR}"
cd "${INSTALL_DIR}"

# 2. Comprobar dependencias (curl, docker, docker compose)
if ! command -v curl >/dev/null 2>&1; then
    echo -e "${RED}[!] Error: 'curl' no está instalado. Instálalo antes de continuar.${NC}"
    exit 1
fi

if ! command -v docker >/dev/null 2>&1; then
    echo -e "${YELLOW}[!] Docker no está instalado en este sistema.${NC}"
    echo -e "${BLUE}[*] Instalando Docker automáticamente vía script oficial...${NC}"
    curl -fsSL https://get.docker.com | sh
    if [ "$EUID" -ne 0 ]; then
        sudo usermod -aG docker "$USER" || true
    fi
    echo -e "${GREEN}[✓] Docker instalado correctamente.${NC}"
fi

# Comprobar docker compose
if docker compose version >/dev/null 2>&1; then
    DOCKER_COMPOSE_CMD="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then
    DOCKER_COMPOSE_CMD="docker-compose"
else
    echo -e "${RED}[!] Error: Docker Compose no está disponible. Por favor instala docker compose plugin.${NC}"
    exit 1
fi

echo -e "${GREEN}[✓] Docker y Compose verificados con éxito.${NC}"

# 3. Descarga de archivos de configuración
echo -e "${BLUE}[*] Descargando componentes del Plano de Control desde GitHub...${NC}"

mkdir -p db

download_file() {
    local remote_path="$1"
    local local_path="$2"
    echo -e "    Descargando: ${local_path}..."
    curl -sSL --fail "${RAW_BASE}/${remote_path}" -o "${local_path}" || {
        echo -e "${RED}[!] Error al descargar ${remote_path}.${NC}"
        exit 1
    }
}

download_file "docker-compose.yml" "docker-compose.yml"
download_file ".env.example" ".env.example"
download_file "db/init.sql" "db/init.sql"

# Crear .env si no existe
if [ ! -f .env ]; then
    cp .env.example .env
fi

echo -e "${GREEN}[✓] Archivos descargados correctamente.${NC}"

# 4. Descarga y arranque de contenedores
echo -e "${BLUE}[*] Descargando imágenes de Docker Hub (PostgreSQL, Chisel y Manager Web)...${NC}"
$DOCKER_COMPOSE_CMD pull

echo -e "${BLUE}[*] Levantando servicios en segundo plano...${NC}"
$DOCKER_COMPOSE_CMD up -d

# 5. Obtener IP del servidor para el acceso
SERVER_IP=$(curl -s --max-time 3 https://ifconfig.me 2>/dev/null || hostname -I | awk '{print $1}' || echo "localhost")

echo -e "\n${GREEN}${BOLD}======================================================================${NC}"
echo -e "${GREEN}${BOLD}   ¡INSTALACIÓN DE UNIVERSAL MANAGER COMPLETADA CON ÉXITO!           ${NC}"
echo -e "${GREEN}${BOLD}======================================================================${NC}"
echo -e "${BOLD}Dashboard Web:${NC}       ${CYAN}http://${SERVER_IP}:8000${NC} (o http://localhost:8000)"
echo -e "${BOLD}Health Check:${NC}        ${CYAN}http://${SERVER_IP}:8000/health${NC}"
echo -e "${BOLD}Túnel Chisel Hub:${NC}    ${YELLOW}Puerto 8002${NC}"
echo -e "${BOLD}Directorio:${NC}          ${INSTALL_DIR}"
echo -e "${GREEN}${BOLD}======================================================================${NC}"
echo -e "${BOLD}Siguiente paso:${NC}"
echo -e "Abre el Dashboard Web para generar tokens de enrolamiento y conectar"
echo -e "tus módulos on-premise (FortiGate, WatchGuard, etc.)."
echo -e "${GREEN}${BOLD}======================================================================${NC}\n"

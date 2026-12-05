-- Universal Manager Network - PostgreSQL Init Script
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    username VARCHAR(50) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    full_name VARCHAR(100),
    email VARCHAR(100),
    role VARCHAR(20) DEFAULT 'admin',
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS sites (
    id SERIAL PRIMARY KEY,
    site_id VARCHAR(50) UNIQUE NOT NULL,
    name VARCHAR(100) NOT NULL,
    vendor VARCHAR(50) NOT NULL, -- 'fortinet', 'watchguard', 'cisco', etc.
    description TEXT DEFAULT '',
    location VARCHAR(100) DEFAULT '',
    auth_token VARCHAR(255),
    endpoint_url VARCHAR(255) NOT NULL, -- e.g. 'http://universal_fortigate_web:8080' or tunnel port
    connection_mode VARCHAR(20) DEFAULT 'direct', -- 'direct' or 'tunnel'
    status VARCHAR(20) DEFAULT 'offline', -- 'online', 'offline', 'warning'
    last_seen TIMESTAMP WITH TIME ZONE,
    total_logs_cache BIGINT DEFAULT 0,
    config JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS enrollment_tokens (
    id SERIAL PRIMARY KEY,
    token VARCHAR(100) UNIQUE NOT NULL,
    label VARCHAR(100) NOT NULL,
    vendor VARCHAR(50) DEFAULT 'all',
    max_uses INT DEFAULT 1,
    uses_count INT DEFAULT 0,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP WITH TIME ZONE
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id SERIAL PRIMARY KEY,
    username VARCHAR(50),
    action VARCHAR(100) NOT NULL,
    details TEXT,
    ip_address VARCHAR(45),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- Usuario inicial: admin / admin123 (SHA-256 + salt precalculado)
-- Salt: umn_admin_salt
-- Hash SHA-256 de ("umn_admin_salt" + "admin123") = c7736f866177bcabdc31d365287f385c2b0e6e736a53d3957ebae16bbff8fa85
INSERT INTO users (username, password_hash, full_name, email, role)
VALUES ('admin', 'umn_admin_salt$c7736f866177bcabdc31d365287f385c2b0e6e736a53d3957ebae16bbff8fa85', 'Administrador Global', 'admin@universalmanager.network', 'admin')
ON CONFLICT (username) DO NOTHING;

-- Sitios pre-configurados para el ambiente local Docker Desktop
INSERT INTO sites (site_id, name, vendor, description, location, endpoint_url, connection_mode, status)
VALUES 
    ('site-fortigate-local', 'Sede Central - FortiGate Datacenter', 'fortinet', 'Firewalls perimetrales FortiGate 60F/100F', 'Santiago, Chile', 'http://universal_fortigate_web:8080', 'direct', 'offline'),
    ('site-watchguard-local', 'Sucursal Norte - WatchGuard Firebox', 'watchguard', 'Firewalls perimetrales WatchGuard M270', 'Antofagasta, Chile', 'http://universal_watchguard_web:8080', 'direct', 'offline')
ON CONFLICT (site_id) DO NOTHING;

-- Token de enrolamiento inicial
INSERT INTO enrollment_tokens (token, label, vendor, max_uses, uses_count, is_active)
VALUES 
    ('umn_live_default_initial_token_2026', 'Token Global de Despliegue', 'all', 100, 0, TRUE)
ON CONFLICT (token) DO NOTHING;

from datetime import datetime
from sqlalchemy import Column, Integer, String, Text, Boolean, BigInteger, DateTime, JSON
from database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    full_name = Column(String(100), default="")
    email = Column(String(100), default="")
    role = Column(String(20), default="admin")
    created_at = Column(DateTime, default=datetime.utcnow)


class Site(Base):
    __tablename__ = "sites"

    id = Column(Integer, primary_key=True, index=True)
    site_id = Column(String(50), unique=True, index=True, nullable=False)
    name = Column(String(100), nullable=False)
    vendor = Column(String(50), nullable=False) # fortinet, watchguard, etc.
    description = Column(Text, default="")
    location = Column(String(100), default="")
    auth_token = Column(String(255), default="")
    endpoint_url = Column(String(255), nullable=False)
    connection_mode = Column(String(20), default="direct") # direct, tunnel
    status = Column(String(20), default="offline") # online, offline, warning
    last_seen = Column(DateTime, nullable=True)
    total_logs_cache = Column(BigInteger, default=0)
    config = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class EnrollmentToken(Base):
    __tablename__ = "enrollment_tokens"

    id = Column(Integer, primary_key=True, index=True)
    token = Column(String(100), unique=True, index=True, nullable=False)
    label = Column(String(100), nullable=False)
    vendor = Column(String(50), default="all")
    max_uses = Column(Integer, default=1)
    uses_count = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), default="system")
    action = Column(String(100), nullable=False)
    details = Column(Text, default="")
    ip_address = Column(String(45), default="")
    created_at = Column(DateTime, default=datetime.utcnow)


class ManagedDevice(Base):
    __tablename__ = "managed_devices"

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(String(64), unique=True, index=True, nullable=False)
    name = Column(String(100), nullable=False)
    vendor = Column(String(50), default="fortigate")
    module_type = Column(String(50), default="manager_fortigate")
    description = Column(Text, default="")
    location = Column(String(100), default="")
    endpoint_url = Column(String(255), nullable=False)
    auth_token = Column(String(255), default="")
    connection_mode = Column(String(20), default="direct")
    status = Column(String(20), default="offline")
    last_seen = Column(DateTime, nullable=True)
    fortigate_host = Column(String(255), default="")
    fortigate_serial = Column(String(100), default="")
    fortigate_version = Column(String(50), default="")
    vdom = Column(String(50), default="root")
    device_info = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

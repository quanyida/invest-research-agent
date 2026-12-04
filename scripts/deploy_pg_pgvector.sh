#!/usr/bin/env bash
# 在 Alibaba Cloud Linux / CentOS / Ubuntu 上部署 PostgreSQL + pgvector
# 用法: DB_PASS='xxx' bash deploy_pg_pgvector.sh
set -euo pipefail

PG_VER="${PG_VER:-16}"
DB_NAME="${DB_NAME:-invest_agent}"
DB_USER="${DB_USER:-invest_agent}"
DB_PASS="${DB_PASS:?需要设置 DB_PASS 环境变量}"

. /etc/os-release
echo "==> 发行版: ${PRETTY_NAME:-$ID}"

install_debian() {
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -y
  apt-get install -y curl ca-certificates gnupg lsb-release
  install -d /usr/share/postgresql-common/pgdg
  curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc
  echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] \
https://apt.postgresql.org/pub/repos/apt $(lsb_release -cs)-pgdg main" \
    > /etc/apt/sources.list.d/pgdg.list
  apt-get update -y
  apt-get install -y "postgresql-${PG_VER}" "postgresql-${PG_VER}-pgvector"
  PG_BIN="/usr/lib/postgresql/${PG_VER}/bin"
  PG_SERVICE="postgresql"
  PG_DATA="/etc/postgresql/${PG_VER}/main"
  PG_CONF="${PG_DATA}/postgresql.conf"
  HBA="${PG_DATA}/pg_hba.conf"
}

install_rhel() {
  local el_ver
  el_ver="$(rpm -E %{rhel})"
  dnf install -y "https://download.postgresql.org/pub/repos/yum/reporpms/EL-${el_ver}-x86_64/pgdg-redhat-repo-latest.noarch.rpm"

  # Alibaba Cloud Linux 的 $releasever 是 3，PGDG 会拼出 rhel-3 的 404 地址；
  # 同时官方 repo 默认启用 14~18 全部版本，1.8G 内存的小机器拉元数据会卡死。
  # 直接重写成只保留 common + 目标版本。
  cat > /etc/yum.repos.d/pgdg-redhat-all.repo <<REPO
[pgdg-common]
name=PostgreSQL common RPMs for RHEL ${el_ver} - \$basearch
baseurl=https://download.postgresql.org/pub/repos/yum/common/redhat/rhel-${el_ver}-\$basearch
enabled=1
gpgcheck=1
gpgkey=file:///etc/pki/rpm-gpg/PGDG-RPM-GPG-KEY-RHEL
module_hotfixes=true

[pgdg${PG_VER}]
name=PostgreSQL ${PG_VER} for RHEL ${el_ver} - \$basearch
baseurl=https://download.postgresql.org/pub/repos/yum/${PG_VER}/redhat/rhel-${el_ver}-\$basearch
enabled=1
gpgcheck=1
gpgkey=file:///etc/pki/rpm-gpg/PGDG-RPM-GPG-KEY-RHEL
module_hotfixes=true
REPO
  dnf clean all >/dev/null 2>&1 || true

  dnf install -y "postgresql${PG_VER}-server" "postgresql${PG_VER}-contrib"
  dnf install -y "pgvector_${PG_VER}" || dnf install -y "postgresql${PG_VER}-pgvector"

  PG_BIN="/usr/pgsql-${PG_VER}/bin"
  PG_SERVICE="postgresql-${PG_VER}"
  PG_DATA="/var/lib/pgsql/${PG_VER}/data"
  PG_CONF="${PG_DATA}/postgresql.conf"
  HBA="${PG_DATA}/pg_hba.conf"

  if [[ ! -f "${PG_DATA}/PG_VERSION" ]]; then
    "${PG_BIN}/postgresql-${PG_VER}-setup" initdb
  fi
  systemctl enable --now "${PG_SERVICE}"
}

case "${ID}" in
  ubuntu|debian) install_debian ;;
  centos|rhel|alinux|rocky|almalinux|anolis) install_rhel ;;
  *) echo "未支持的发行版: ${ID}"; exit 1 ;;
esac

echo "==> 调优参数（面向 2G 内存的小机器）"
if ! grep -q "PGVECTOR_TUNED" "${PG_CONF}"; then
  cat >> "${PG_CONF}" <<'EOF'

# PGVECTOR_TUNED
listen_addresses = 'localhost'
shared_buffers = 512MB
effective_cache_size = 1GB
maintenance_work_mem = 128MB
work_mem = 8MB
max_connections = 100
wal_buffers = 16MB
random_page_cost = 1.1
effective_io_concurrency = 200
EOF
fi

echo "==> 配置认证方式（本地 scram-sha-256）"
if ! grep -q "PGVECTOR_SETUP" "${HBA}"; then
  cp "${HBA}" "${HBA}.bak.$(date +%s)"
  {
    echo "# PGVECTOR_SETUP"
    echo "host    all             all             127.0.0.1/32            scram-sha-256"
    echo "host    all             all             ::1/128                 scram-sha-256"
  } >> "${HBA}"
fi
systemctl reload "${PG_SERVICE}"

echo "==> 等待 PostgreSQL 就绪"
for _ in $(seq 1 30); do
  "${PG_BIN}/pg_isready" -q && break
  sleep 1
done

echo "==> 创建业务用户与数据库"
su - postgres -c "psql -v ON_ERROR_STOP=1" <<SQL
DO \$\$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '${DB_USER}') THEN
    CREATE ROLE ${DB_USER} LOGIN PASSWORD '${DB_PASS}';
  ELSE
    ALTER ROLE ${DB_USER} WITH LOGIN PASSWORD '${DB_PASS}';
  END IF;
END
\$\$;
SQL

if ! su - postgres -c "psql -tAc \"SELECT 1 FROM pg_database WHERE datname='${DB_NAME}'\"" | grep -q 1; then
  su - postgres -c "createdb -O ${DB_USER} ${DB_NAME}"
fi

echo "==> 启用 pgvector 扩展"
su - postgres -c "psql -v ON_ERROR_STOP=1 -d ${DB_NAME} -c 'CREATE EXTENSION IF NOT EXISTS vector;'"

echo "==> 验证"
su - postgres -c "psql -d ${DB_NAME} -tAc \"SELECT 'pgvector ' || extversion FROM pg_extension WHERE extname='vector';\""
su - postgres -c "psql -d ${DB_NAME} -tAc 'SELECT version();'"
PGPASSWORD="${DB_PASS}" psql -h 127.0.0.1 -U "${DB_USER}" -d "${DB_NAME}" -tAc "SELECT 'app-user login OK';"

echo ""
echo "完成。PostgreSQL ${PG_VER} + pgvector 已就绪。"
echo "  数据库: ${DB_NAME}   用户: ${DB_USER}"
echo "  监听: localhost:5432（未对公网开放）"
echo "  本地连接: ssh -L 55432:localhost:5432 root@<ip> -N"

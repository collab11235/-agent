"""Start the Windows workbench and its local PostgreSQL on loopback."""
import argparse
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time

from cryptography.fernet import Fernet
import psycopg


PROJECT = Path(__file__).resolve().parents[1]


def database_password(root: Path) -> str:
    encrypted = root / "db-password.enc"
    key = root / "db-key"
    if encrypted.exists():
        # Earlier 8193 installations used the existing model settings key.
        legacy = root / "cache" / "model-settings" / "key"
        cipher = Fernet((key if key.exists() else legacy).read_bytes())
        return cipher.decrypt(encrypted.read_bytes()).decode()
    if not key.exists():
        with key.open("xb") as stream:
            stream.write(Fernet.generate_key())
    cipher = Fernet(key.read_bytes())
    password = secrets.token_hex(24)
    with encrypted.open("xb") as stream:
        stream.write(cipher.encrypt(password.encode()))
    return password


def open_port(port: int) -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", port))
        return listener.getsockname()[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8193)
    parser.add_argument("--run-dir", type=Path, default=PROJECT / "cache" / "local-service")
    parser.add_argument("--frontend-dir", type=Path)
    args = parser.parse_args()
    root = args.run_dir.resolve()
    frontend = args.frontend_dir or PROJECT / "ui" / "dist"
    if args.frontend_dir is None and (root / "frontend" / "index.html").is_file():
        frontend = root / "frontend"
    frontend = frontend.resolve()
    if not (frontend / "index.html").is_file() or not (frontend / "assets").is_dir():
        parser.error("前端尚未构建。请先在 ui 目录运行 npm run build。")
    try:
        import embedded_postgres
    except ImportError:
        parser.error("请安装 Windows 本机运行依赖 embedded-postgres。")
    bins = Path(embedded_postgres.__file__).resolve().parent / "pginstall" / "bin"
    if not (bins / "postgres.exe").is_file():
        parser.error("找不到随 embedded-postgres 提供的 Windows 数据库程序。")
    try:
        open_port(args.port)
    except OSError:
        parser.error(f"端口 {args.port} 已被占用，请先停止已有服务。")

    root.mkdir(parents=True, exist_ok=True)
    data = root / "db"
    password = database_password(root)
    if not (data / "PG_VERSION").exists():
        pwfile = root / "init-password"
        try:
            pwfile.write_text(password + "\n", encoding="utf-8")
            subprocess.run([str(bins / "initdb.exe"), "-D", str(data), "-A", "scram-sha-256", "-U", "hopewise",
                            "-E", "UTF8", "--no-locale", "--pwfile", str(pwfile)], check=True)
        finally:
            pwfile.unlink(missing_ok=True)

    db_port = open_port(0)
    existing_db = False
    pid_file = data / "postmaster.pid"
    if pid_file.exists():
        try:
            existing_port = int(pid_file.read_text().splitlines()[3])
            with psycopg.connect(host="127.0.0.1", port=existing_port, user="hopewise",
                                 password=password, dbname="postgres", connect_timeout=2) as conn:
                actual_data = Path(conn.execute("SHOW data_directory").fetchone()[0]).resolve()
                if actual_data != data:
                    raise RuntimeError("数据库目录与本项目不符，已停止启动。")
            db_port = existing_port
            existing_db = True
        except (psycopg.OperationalError, ValueError, IndexError):
            pass
    dsn = f"postgresql://hopewise:{password}@127.0.0.1:{db_port}/postgres"
    os.environ.update(DATABASE_URL=dsn, CACHE_DIR=str(root / "cache"), UPLOAD_DIR=str(root / "uploads"))
    # The Feishu worker inherits the same database connection and local backend port.
    os.environ.setdefault("FEISHU_BACKEND_URL", f"http://127.0.0.1:{args.port}")
    with (root / "postgres.log").open("a", encoding="utf-8") as log:
        db = None if existing_db else subprocess.Popen(
            [str(bins / "postgres.exe"), "-D", str(data), "-h", "127.0.0.1", "-p", str(db_port)],
            stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            for _ in range(100):
                if db is not None and db.poll() is not None:
                    raise RuntimeError("本机数据库启动失败，请查看 postgres.log。")
                try:
                    with psycopg.connect(dsn, connect_timeout=1):
                        break
                except psycopg.OperationalError:
                    time.sleep(.15)
            else:
                raise RuntimeError("本机数据库启动超时。")

            from fastapi.responses import FileResponse
            from fastapi.staticfiles import StaticFiles
            import uvicorn
            from server.main import app

            @app.get("/", include_in_schema=False)
            def index():
                return FileResponse(frontend / "index.html", headers={"Cache-Control": "no-store"})

            app.mount("/assets", StaticFiles(directory=frontend / "assets"), name="local-assets")
            uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)
        finally:
            if db is not None and db.poll() is None:
                subprocess.run([str(bins / "pg_ctl.exe"), "-D", str(data), "-w", "stop", "-m", "fast"], check=True)
                db.wait(timeout=15)


if __name__ == "__main__":
    main()

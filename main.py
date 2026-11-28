
import os
import time
import secrets
import string
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from sqlalchemy import (
    create_engine, Column, String, Integer, BigInteger,
    Text, ForeignKey, func
)
from sqlalchemy.orm import declarative_base, sessionmaker

from telegram import Update
from telegram.ext import (
    Application, CommandHandler, ContextTypes
)

# =========================================================
# CONFIG
# =========================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("6406452366, 7446153756", "").split(",")
    if x.strip().isdigit()
}

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///licenses.db")

# Render PostgreSQL URL normalization
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgres://", "postgresql://", 1
    )

if DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgresql://", "postgresql+psycopg://", 1
    )

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
)

SessionLocal = sessionmaker(
    bind=engine,
    expire_on_commit=False
)

Base = declarative_base()

# =========================================================
# DATABASE
# =========================================================

class License(Base):
    __tablename__ = "licenses"

    license_key = Column(String(64), primary_key=True)
    expires_at = Column(BigInteger, nullable=False)
    device_limit = Column(Integer, default=1, nullable=False)
    status = Column(String(20), default="active", nullable=False)
    created_at = Column(BigInteger, nullable=False)

class Device(Base):
    __tablename__ = "devices"

    id = Column(Integer, primary_key=True, autoincrement=True)
    license_key = Column(
        String(64),
        ForeignKey("licenses.license_key"),
        nullable=False
    )
    device_id = Column(String(255), nullable=False)
    bound_at = Column(BigInteger, nullable=False)

class Setting(Base):
    __tablename__ = "settings"

    name = Column(String(100), primary_key=True)
    value = Column(Text, nullable=False)

def init_db():
    Base.metadata.create_all(engine)

    with SessionLocal() as db:
        if db.get(Setting, "maintenance") is None:
            db.add(Setting(name="maintenance", value="0"))
            db.commit()

def get_setting(name):
    with SessionLocal() as db:
        item = db.get(Setting, name)
        return item.value if item else None

def set_setting(name, value):
    with SessionLocal() as db:
        item = db.get(Setting, name)
        if item is None:
            item = Setting(name=name, value=str(value))
            db.add(item)
        else:
            item.value = str(value)
        db.commit()

def make_key():
    alphabet = string.ascii_uppercase + string.digits
    return "AEP-" + "".join(
        secrets.choice(alphabet) for _ in range(24)
    )

def is_admin(update: Update):
    user = update.effective_user
    return user is not None and user.id in ADMIN_IDS

def timestamp():
    return int(time.time())

# =========================================================
# API MODELS
# =========================================================

class LicenseRequest(BaseModel):
    license_key: str = Field(min_length=5, max_length=64)
    device_id: str = Field(min_length=3, max_length=255)

# =========================================================
# LICENSE FUNCTIONS
# =========================================================

def activate_license(key, device_id):
    key = key.strip().upper()
    device_id = device_id.strip()

    with SessionLocal() as db:
        lic = db.get(License, key)

        if lic is None:
            return False, "invalid_key"

        if lic.status != "active":
            return False, "key_disabled"

        if lic.expires_at <= timestamp():
            return False, "expired"

        existing = db.query(Device).filter(
            Device.license_key == key,
            Device.device_id == device_id
            ).first()

        if existing:
            return True, "already_activated"

        device_count = db.query(Device).filter(
            Device.license_key == key
        ).count()

        if device_count >= lic.device_limit:
            return False, "device_limit"

        db.add(Device(
            license_key=key,
            device_id=device_id,
            bound_at=timestamp()
        ))
        db.commit()

        return True, "activated"

def verify_license(key, device_id):
    key = key.strip().upper()
    device_id = device_id.strip()

    with SessionLocal() as db:
        lic = db.get(License, key)

        if not lic:
            return False, "invalid_key"

        if lic.status != "active":
            return False, "key_disabled"

        if lic.expires_at <= timestamp():
            return False, "expired"

        device = db.query(Device).filter(
            Device.license_key == key,
            Device.device_id == device_id
        ).first()

        if not device:
            return False, "device_not_registered"

        return True, "valid"

# =========================================================
# FASTAPI
# =========================================================

bot_app = None

@asynccontextmanager
async def lifespan(app: FastAPI):
    global bot_app

    init_db()

    if BOT_TOKEN:
        bot_app = Application.builder().token(BOT_TOKEN).build()

        bot_app.add_handler(CommandHandler("start", start_cmd))
        bot_app.add_handler(CommandHandler("gen", gen_cmd))
        bot_app.add_handler(CommandHandler("ban", ban_cmd))
        bot_app.add_handler(CommandHandler("unban", unban_cmd))
        bot_app.add_handler(CommandHandler("reset", reset_cmd))
        bot_app.add_handler(CommandHandler("info", info_cmd))
        bot_app.add_handler(CommandHandler("stats", stats_cmd))
        bot_app.add_handler(CommandHandler("maintenance", maintenance_cmd))

        await bot_app.initialize()
        await bot_app.start()
        await bot_app.updater.start_polling()

        print("Telegram bot polling started")

    yield

    if bot_app:
        await bot_app.updater.stop()
        await bot_app.stop()
        await bot_app.shutdown()

app = FastAPI(
    title="Asset Editor Pro License API",
    version="1.0.0",
    lifespan=lifespan
)

@app.get("/")
def home():
    return {
        "name": "Asset Editor Pro",
        "server": "online",
        "version": "1.0.0"
    }

@app.get("/health")
def health():
    return {"status": "online"}

@app.post("/activate")
def activate(data: LicenseRequest):
    if get_setting("maintenance") == "1":
        raise HTTPException(503, "maintenance")

    success, reason = activate_license(
        data.license_key,
        data.device_id
    )

    if not success:
        raise HTTPException(403, reason)

    return {
        "success": True,
        "status": reason,
        "message": "Activation successful"
    }

@app.post("/verify")
def verify(data: LicenseRequest):
    if get_setting("maintenance") == "1":
        raise HTTPException(503, "maintenance")

    success, reason = verify_license(
        data.license_key,
        data.device_id
    )

    if not success:
        raise HTTPException(403, reason)

    return {
        "success": True,
        "status": "active"
    }

# =========================================================
# TELEGRAM COMMANDS
# =========================================================

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        await update.message.reply_text("⛔ Access denied.")
        return

    await update.message.reply_text(
        "🛡 ASSET EDITOR PRO ADMIN\n\n"
        "/gen 30 1 - Generate key\n"
        "/ban KEY - Ban license\n"
        "/unban KEY - Unban license\n"
        "/reset KEY - Reset devices\n"
        "/info KEY - License details\n"
        "/stats - Statistics\n"
        "/maintenance on/off"
    )

async def gen_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return

    try:
        days = int(context.args[0])
        device_limit = int(context.args[1]) if len(context.args) > 1 else 1

        if not (1 <= days <= 3650):
            raise ValueError("Days must be between 1 and 3650")

        if not (1 <= device_limit <= 100):
            raise ValueError("Device limit must be between 1 and 100")

        key = make_key()
        expiry = timestamp() + days * 86400

        with SessionLocal() as db:
            db.add(License(
                license_key=key,
                expires_at=expiry,
                device_limit=device_limit,
                status="active",
                created_at=timestamp()
            ))
            db.commit()

        await update.message.reply_text(
            f"✅ KEY GENERATED\n\n"
            f"🔑 {key}\n"
            f"📅 Days: {days}\n"
            f"📱 Devices: {device_limit}"
        )

    except (ValueError, IndexError):
        await update.message.reply_text(
            "Usage:\n/gen 7 1\n/gen 30 2\n/gen 365 1"
        )

async def ban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return

    if not context.args:
        await update.message.reply_text("Usage: /ban KEY")
        return

    key = context.args[0].upper()

    with SessionLocal() as db:
        lic = db.get(License, key)
        if lic:
            lic.status = "banned"
            db.commit()

    await update.message.reply_text(
        "🚫 License banned." if lic else "Key not found."
    )

async def unban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return

    if not context.args:
        await update.message.reply_text("Usage: /unban KEY")
        return

    key = context.args[0].upper()

    with SessionLocal() as db:
        lic = db.get(License, key)
        if lic:
            lic.status = "active"
            db.commit()

    await update.message.reply_text(
        "✅ License activated." if lic else "Key not found."
    )

async def reset_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return

    if not context.args:
        await update.message.reply_text("Usage: /reset KEY")
        return

    key = context.args[0].upper()

    with SessionLocal() as db:
        count = db.query(Device).filter(
            Device.license_key == key
        ).delete()
        db.commit()

    await update.message.reply_text(
        f"♻️ Reset complete. Removed {count} device(s)."
    )

async def info_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return

    if not context.args:
        await update.message.reply_text("Usage: /info KEY")
        return

    key = context.args[0].upper()

    with SessionLocal() as db:
        lic = db.get(License, key)

        if not lic:
            await update.message.reply_text("Key not found.")
            return

        devices = db.query(Device).filter(
            Device.license_key == key
        ).all()

        device_text = "\n".join(
            d.device_id for d in devices
        ) or "No devices bound"

        expiry_text = time.strftime(
            "%Y-%m-%d %H:%M UTC",
            time.gmtime(lic.expires_at)
        )

        message = (
            f"🔑 {lic.license_key}\n"
            f"📌 Status: {lic.status}\n"
            f"📱 Devices: {len(devices)}/{lic.device_limit}\n"
            f"📅 Expires: {expiry_text}\n\n"
            f"Bound Devices:\n{device_text}"
        )

    await update.message.reply_text(message)

async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return

    with SessionLocal() as db:
        total = db.query(License).count()
        active = db.query(License).filter(
            License.status == "active"
        ).count()
        banned = db.query(License).filter(
            License.status == "banned"
        ).count()
        expired = db.query(License).filter(
            License.expires_at <= timestamp()
        ).count()
        bound = db.query(Device).count()

    await update.message.reply_text(
        "📊 ASSET EDITOR PRO STATS\n\n"
        f"Total keys: {total}\n"
        f"Active keys: {active}\n"
        f"Banned keys: {banned}\n"
        f"Expired keys: {expired}\n"
        f"Bound devices: {bound}"
    )

async def maintenance_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return

    if not context.args or context.args[0] not in ("on", "off"):
        await update.message.reply_text(
            "Usage: /maintenance on\n"
            "       /maintenance off"
        )
        return

    value = "1" if context.args[0] == "on" else "0"
    set_setting("maintenance", value)

    await update.message.reply_text(
        "🛠 Maintenance enabled." if value == "1"
        else "✅ Maintenance disabled."
    )

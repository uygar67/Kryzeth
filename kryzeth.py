"""
KRYZETH SYSTEM V5.4 | ADVANCED EDITION
Python 3.10+ | discord.py 2.4+
Kurulum: pip install -U discord.py
"""

import os
import re
import asyncio
import logging
import random
import sqlite3
import datetime as dt
import platform
from collections import defaultdict, deque
from typing import Optional

import discord
from discord.ext import commands, tasks
from discord import app_commands

# ================= CONFIG =================

TOKEN = "BOT_TOKEN_HERE"  #change bot token
OWNER_ID = 1554111825329659996
VERSION = "5.4"
PURPLE = discord.Color.from_rgb(120, 65, 220)
DB_PATH = "kryzeth.db"
MAINTENANCE_MODE = False

# Anti-spam ayarları
SPAM_LIMIT = 6
SPAM_WINDOW = 8
SPAM_TIMEOUT_MINUTES = 2

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
)
logger = logging.getLogger("KRYZETH")

# ================= DATABASE =================

db = sqlite3.connect(DB_PATH)
db.row_factory = sqlite3.Row
db.execute("PRAGMA journal_mode=WAL")
db.execute("PRAGMA foreign_keys=ON")

db.executescript("""
CREATE TABLE IF NOT EXISTS warnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    moderator_id INTEGER NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message TEXT NOT NULL,
    due_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    guild_id INTEGER PRIMARY KEY,
    log_channel_id INTEGER,
    welcome_channel_id INTEGER,
    welcome_message TEXT
);
CREATE TABLE IF NOT EXISTS guard_settings (
    guild_id INTEGER PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS guard_trusted (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY(guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS protection_settings (
    guild_id INTEGER PRIMARY KEY,
    anti_spam INTEGER NOT NULL DEFAULT 0,
    anti_link INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tickets (
    channel_id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    opener_id INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
""")
db.commit()


def utcnow():
    return dt.datetime.now(dt.timezone.utc)


def make_embed(title, description="", color=PURPLE):
    e = discord.Embed(
        title=f"◆ {title}",
        description=description,
        color=color,
        timestamp=utcnow()
    )
    e.set_footer(text=f"Kryzeth System • V{VERSION}")
    return e


def owner_only():
    async def predicate(interaction):
        return interaction.user.id == OWNER_ID
    return app_commands.check(predicate)


async def respond(interaction, content=None, **kwargs):
    if interaction.response.is_done():
        await interaction.followup.send(content, **kwargs)
    else:
        await interaction.response.send_message(content, **kwargs)


async def get_log_channel(guild):
    row = db.execute(
        "SELECT log_channel_id FROM settings WHERE guild_id=?",
        (guild.id,)
    ).fetchone()
    if not row or not row["log_channel_id"]:
        return None
    return guild.get_channel(row["log_channel_id"])


async def log_action(guild, title, description):
    channel = await get_log_channel(guild)
    if channel:
        try:
            await channel.send(
                embed=make_embed(title, description),
                allowed_mentions=discord.AllowedMentions.none()
            )
        except discord.HTTPException:
            logger.exception("Log gönderilemedi")


async def hierarchy_error(interaction, member):
    guild = interaction.guild
    if guild is None:
        return "Bu komut sunucuda kullanılabilir."
    if member.id == interaction.user.id:
        return "Kendine işlem uygulayamazsın."
    if member.id == guild.owner_id:
        return "Sunucu sahibine işlem uygulanamaz."
    if interaction.user.id != guild.owner_id and member.top_role >= interaction.user.top_role:
        return "Üyenin rolü seninkine eşit veya daha yüksek."
    me = guild.me
    if me is None or member.top_role >= me.top_role:
        return "Botun rolü hedef üyeden yukarıda olmalı."
    return None


# ================= BOT =================

intents = discord.Intents.default()
intents.guilds = True
intents.members = True
intents.message_content = True

message_cache = defaultdict(lambda: deque())


class KryzethBot(commands.Bot):
    async def setup_hook(self):
        await self.tree.sync()
        self.add_view(TicketPanelView())
        self.add_view(TicketControlView())
        reminder_worker.start()
        logger.info("Slash komutları senkronize edildi.")

    async def on_ready(self):
        logger.info(
            "KRYZETH V%s ONLINE | %s | %s sunucu",
            VERSION, self.user, len(self.guilds)
        )
        await self.change_presence(
            activity=discord.Activity(
                type=discord.ActivityType.watching,
                name="sahibim @veyronssx"
            )
        )


bot = KryzethBot(
    command_prefix="!",
    intents=intents,
    owner_id=OWNER_ID
)


async def global_check(interaction):
    if MAINTENANCE_MODE and interaction.user.id != OWNER_ID:
        await respond(interaction, "Kryzeth bakım modunda.", ephemeral=True)
        return False
    return True


bot.tree.interaction_check = global_check


# ================= GUARD =================

async def guard_check(member):
    guild = member.guild
    if not member.bot:
        return

    row = db.execute(
        "SELECT enabled FROM guard_settings WHERE guild_id=?",
        (guild.id,)
    ).fetchone()
    if not row or not row["enabled"]:
        return

    inviter = None
    if guild.me and guild.me.guild_permissions.view_audit_log:
        try:
            await asyncio.sleep(2)
            async for entry in guild.audit_logs(
                limit=15, action=discord.AuditLogAction.bot_add
            ):
                age = (utcnow() - entry.created_at).total_seconds()
                if entry.target and entry.target.id == member.id and age < 30:
                    inviter = entry.user
                    break
        except discord.HTTPException:
            logger.exception("Guard audit log hatası")

    if inviter is None:
        await log_action(
            guild, "GUARD WARNING",
            f"Yeni bot: {member} (`{member.id}`). Davet eden doğrulanamadı."
        )
        return

    trusted = db.execute(
        "SELECT 1 FROM guard_trusted WHERE guild_id=? AND user_id=?",
        (guild.id, inviter.id)
    ).fetchone()

    if inviter.id in (guild.owner_id, OWNER_ID) or trusted:
        await log_action(
            guild, "GUARD APPROVED",
            f"{member} botunu {inviter} ekledi. İşlem izinli."
        )
        return

    removed = False
    try:
        await member.kick(reason="Kryzeth Guard: Güvenilmeyen bot ekleme")
        removed = True
    except discord.HTTPException:
        logger.exception("Guard botu çıkaramadı")

    await log_action(
        guild, "GUARD SECURITY ALERT",
        f"**Bot:** {member} (`{member.id}`)\n"
        f"**Ekleyen:** {inviter} (`{inviter.id}`)\n"
        f"**Bot çıkarıldı:** {'Evet' if removed else 'Hayır'}\n"
        "Davet eden kullanıcıya otomatik ceza uygulanmadı; yetkili incelemesi gerekli."
    )


@bot.event
async def on_member_join(member):
    if member.bot:
        await guard_check(member)
    else:
        row = db.execute(
            "SELECT welcome_channel_id, welcome_message FROM settings WHERE guild_id=?",
            (member.guild.id,)
        ).fetchone()
        if row and row["welcome_channel_id"]:
            channel = member.guild.get_channel(row["welcome_channel_id"])
            if channel:
                template = row["welcome_message"] or "Hoş geldin {user}! Sunucuda {count}. üyesin."
                message = template.replace("{user}", member.mention)
                message = message.replace("{server}", member.guild.name)
                message = message.replace("{count}", str(member.guild.member_count or 0))
                try:
                    await channel.send(
                        message,
                        allowed_mentions=discord.AllowedMentions(users=True)
                    )
                except discord.HTTPException:
                    logger.exception("Hoş geldin mesajı gönderilemedi")


@bot.tree.command(name="guard", description="Guard sistemini açar veya kapatır.")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.guild_only()
async def guard(interaction, durum: bool):
    db.execute("""
        INSERT INTO guard_settings(guild_id, enabled) VALUES(?,?)
        ON CONFLICT(guild_id) DO UPDATE SET enabled=excluded.enabled
    """, (interaction.guild.id, int(durum)))
    db.commit()
    await respond(
        interaction,
        embed=make_embed("KRYZETH GUARD", f"Durum: **{'AKTİF 🛡️' if durum else 'KAPALI'}**"),
        ephemeral=True
    )


@bot.tree.command(name="guardekle", description="Guard güvenilir listesine kullanıcı ekler.")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.guild_only()
async def guardekle(interaction, member: discord.Member):
    db.execute("INSERT OR IGNORE INTO guard_trusted VALUES(?,?)",
               (interaction.guild.id, member.id))
    db.commit()
    await respond(interaction, f"✅ {member.mention} güvenilir listeye eklendi.", ephemeral=True)


@bot.tree.command(name="guardcikar", description="Guard güvenilir listesinden kullanıcı çıkarır.")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.guild_only()
async def guardcikar(interaction, member: discord.Member):
    db.execute("DELETE FROM guard_trusted WHERE guild_id=? AND user_id=?",
               (interaction.guild.id, member.id))
    db.commit()
    await respond(interaction, f"🗑️ {member.mention} güvenilir listeden çıkarıldı.", ephemeral=True)


# ================= ANTI-SPAM / ANTI-LINK =================

URL_PATTERN = re.compile(r"(https?://|www\.|discord\.gg/)", re.IGNORECASE)


@bot.event
async def on_message(message):
    if message.author.bot or not message.guild:
        return

    row = db.execute(
        "SELECT anti_spam, anti_link FROM protection_settings WHERE guild_id=?",
        (message.guild.id,)
    ).fetchone()

    if row:
        # Yönetici ve sunucu sahibi koruma filtresinden muaf.
        protected = message.author.guild_permissions.administrator or message.author.id == message.guild.owner_id

        if not protected and row["anti_link"] and URL_PATTERN.search(message.content):
            try:
                await message.delete()
                await message.channel.send(
                    f"{message.author.mention}, bu kanalda bağlantı paylaşımı kapalı.",
                    delete_after=5,
                    allowed_mentions=discord.AllowedMentions(users=True)
                )
                await log_action(message.guild, "ANTI-LINK", f"{message.author} bağlantı mesajı kaldırıldı.")
            except discord.HTTPException:
                pass
            return

        if not protected and row["anti_spam"]:
            now = dt.datetime.now().timestamp()
            bucket = message_cache[(message.guild.id, message.author.id)]
            bucket.append(now)
            while bucket and now - bucket[0] > SPAM_WINDOW:
                bucket.popleft()

            if len(bucket) >= SPAM_LIMIT:
                bucket.clear()
                try:
                    await message.author.timeout(
                        dt.timedelta(minutes=SPAM_TIMEOUT_MINUTES),
                        reason="Kryzeth Anti-Spam"
                    )
                    await log_action(
                        message.guild, "ANTI-SPAM",
                        f"{message.author} otomatik olarak {SPAM_TIMEOUT_MINUTES} dakika susturuldu."
                    )
                    await message.channel.send(
                        f"🛡️ {message.author.mention} spam nedeniyle geçici olarak susturuldu.",
                        delete_after=6,
                        allowed_mentions=discord.AllowedMentions(users=True)
                    )
                except discord.HTTPException:
                    logger.exception("Anti-spam timeout uygulanamadı")
                return

    await bot.process_commands(message)


async def set_protection(guild_id, field, enabled):
    if field not in ("anti_spam", "anti_link"):
        raise ValueError("Geçersiz koruma alanı")
    db.execute(f"""
        INSERT INTO protection_settings(guild_id, {field}) VALUES(?,?)
        ON CONFLICT(guild_id) DO UPDATE SET {field}=excluded.{field}
    """, (guild_id, int(enabled)))
    db.commit()


@bot.tree.command(name="antispam", description="Anti-spam korumasını açar veya kapatır.")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.guild_only()
async def antispam(interaction, durum: bool):
    await set_protection(interaction.guild.id, "anti_spam", durum)
    await respond(interaction, f"🛡️ Anti-spam: **{'AÇIK' if durum else 'KAPALI'}**", ephemeral=True)


@bot.tree.command(name="antilink", description="Anti-link korumasını açar veya kapatır.")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.guild_only()
async def antilink(interaction, durum: bool):
    await set_protection(interaction.guild.id, "anti_link", durum)
    await respond(interaction, f"🔗 Anti-link: **{'AÇIK' if durum else 'KAPALI'}**", ephemeral=True)


# ================= TICKET SYSTEM =================

class TicketPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Destek Talebi Oluştur",
        style=discord.ButtonStyle.primary,
        emoji="🎫",
        custom_id="kryzeth:ticket:create"
    )
    async def create_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        if guild is None:
            return await respond(interaction, "Bu işlem sunucuda kullanılabilir.", ephemeral=True)

        existing = db.execute(
            "SELECT channel_id FROM tickets WHERE guild_id=? AND opener_id=?",
            (guild.id, interaction.user.id)
        ).fetchone()
        if existing:
            channel = guild.get_channel(existing["channel_id"])
            if channel:
                return await respond(interaction, f"Açık talebin zaten var: {channel.mention}", ephemeral=True)
            db.execute("DELETE FROM tickets WHERE channel_id=?", (existing["channel_id"],))
            db.commit()

        category = discord.utils.get(guild.categories, name="Tickets")
        if category is None:
            try:
                category = await guild.create_category("Tickets", reason="Kryzeth ticket sistemi")
            except discord.HTTPException:
                return await respond(interaction, "Ticket kategorisi oluşturulamadı.", ephemeral=True)

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True
            ),
        }
        if guild.me:
            overwrites[guild.me] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_channels=True, read_message_history=True
            )

        try:
            channel = await guild.create_text_channel(
                f"ticket-{interaction.user.name[:20]}",
                category=category,
                overwrites=overwrites,
                reason=f"Ticket açan: {interaction.user}"
            )
            db.execute(
                "INSERT INTO tickets VALUES(?,?,?,?)",
                (channel.id, guild.id, interaction.user.id, utcnow().isoformat())
            )
            db.commit()
            await channel.send(
                content=interaction.user.mention,
                embed=make_embed("SUPPORT TICKET", "Destek talebin açıldı. Yetkili ekibin seninle ilgilenecek."),
                view=TicketControlView(),
                allowed_mentions=discord.AllowedMentions(users=True)
            )
            await respond(interaction, f"🎫 Ticket oluşturuldu: {channel.mention}", ephemeral=True)
            await log_action(guild, "TICKET OPENED", f"{interaction.user} bir ticket açtı: {channel.mention}")
        except discord.HTTPException:
            logger.exception("Ticket oluşturulamadı")
            await respond(interaction, "Ticket oluşturulamadı. Botun kanal yönetme yetkisini kontrol et.", ephemeral=True)


class TicketControlView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Ticket Kapat",
        style=discord.ButtonStyle.danger,
        emoji="🔒",
        custom_id="kryzeth:ticket:close"
    )
    async def close_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        row = db.execute(
            "SELECT opener_id FROM tickets WHERE channel_id=?",
            (interaction.channel_id,)
        ).fetchone()
        if not row:
            return await respond(interaction, "Bu kanal kayıtlı bir ticket değil.", ephemeral=True)

        if interaction.user.id != row["opener_id"] and not interaction.user.guild_permissions.manage_channels:
            return await respond(interaction, "Bu ticket'ı kapatma yetkin yok.", ephemeral=True)

        await respond(interaction, "🔒 Ticket 5 saniye içinde kapatılacak.", ephemeral=True)
        await log_action(interaction.guild, "TICKET CLOSED", f"{interaction.channel} • Kapatan: {interaction.user}")
        await asyncio.sleep(5)
        db.execute("DELETE FROM tickets WHERE channel_id=?", (interaction.channel_id,))
        db.commit()
        try:
            await interaction.channel.delete(reason=f"Ticket kapatıldı: {interaction.user}")
        except discord.HTTPException:
            logger.exception("Ticket kanalı silinemedi")


@bot.tree.command(name="ticketpanel", description="Destek paneli gönderir.")
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.guild_only()
async def ticketpanel(interaction):
    await interaction.response.send_message(
        embed=make_embed("KRYZETH SUPPORT", "Destek almak için aşağıdaki butona basarak ticket oluşturabilirsin."),
        view=TicketPanelView()
    )


# ================= WELCOME CONFIG =================

@bot.tree.command(name="hosgeldin", description="Hoş geldin kanalını ve mesajını ayarlar.")
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.guild_only()
async def hosgeldin(
    interaction,
    channel: discord.TextChannel,
    mesaj: str = "Hoş geldin {user}! {server} sunucusunda {count}. üyesin."
):
    if len(mesaj) > 1000:
        return await respond(interaction, "Mesaj en fazla 1000 karakter olabilir.", ephemeral=True)
    db.execute("""
        INSERT INTO settings(guild_id, welcome_channel_id, welcome_message)
        VALUES(?,?,?)
        ON CONFLICT(guild_id) DO UPDATE SET
        welcome_channel_id=excluded.welcome_channel_id,
        welcome_message=excluded.welcome_message
    """, (interaction.guild.id, channel.id, mesaj))
    db.commit()
    await respond(interaction, f"👋 Hoş geldin mesajı {channel.mention} kanalına ayarlandı.", ephemeral=True)


# ================= REMINDERS =================

@tasks.loop(seconds=15)
async def reminder_worker():
    due = db.execute(
        "SELECT * FROM reminders WHERE due_at<=?",
        (utcnow().isoformat(),)
    ).fetchall()

    for item in due:
        channel = bot.get_channel(item["channel_id"])
        if channel is None:
            try:
                channel = await bot.fetch_channel(item["channel_id"])
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                db.execute("DELETE FROM reminders WHERE id=?", (item["id"],))
                db.commit()
                continue
        try:
            await channel.send(
                f"<@{item['user_id']}> ⏰ Hatırlatman: **{item['message']}**",
                allowed_mentions=discord.AllowedMentions(users=True)
            )
            db.execute("DELETE FROM reminders WHERE id=?", (item["id"],))
            db.commit()
        except discord.HTTPException:
            logger.exception("Hatırlatma gönderilemedi")


@reminder_worker.before_loop
async def before_reminder_worker():
    await bot.wait_until_ready()


@bot.tree.command(name="hatirlat", description="Hatırlatma oluşturur.")
async def hatirlat(interaction, dakika: app_commands.Range[int, 1, 10080], mesaj: str):
    if len(mesaj) > 1000:
        return await respond(interaction, "Mesaj en fazla 1000 karakter olabilir.", ephemeral=True)
    due = (utcnow() + dt.timedelta(minutes=dakika)).isoformat()
    db.execute(
        "INSERT INTO reminders(user_id,channel_id,message,due_at) VALUES(?,?,?,?)",
        (interaction.user.id, interaction.channel_id, mesaj, due)
    )
    db.commit()
    await respond(interaction, f"⏰ Hatırlatma {dakika} dakika sonra gönderilecek.", ephemeral=True)


# ================= MODERATION =================

@bot.tree.command(name="ban", description="Üyeyi yasaklar.")
@app_commands.checks.has_permissions(ban_members=True)
@app_commands.guild_only()
async def ban(interaction, member: discord.Member, sebep: str = "Belirtilmedi"):
    error = await hierarchy_error(interaction, member)
    if error:
        return await respond(interaction, error, ephemeral=True)
    try:
        await member.ban(reason=sebep, delete_message_seconds=0)
        await respond(interaction, f"🔨 {member} yasaklandı.")
        await log_action(interaction.guild, "BAN", f"{member} • {sebep}")
    except discord.HTTPException:
        await respond(interaction, "Ban başarısız.", ephemeral=True)


@bot.tree.command(name="kick", description="Üyeyi sunucudan atar.")
@app_commands.checks.has_permissions(kick_members=True)
@app_commands.guild_only()
async def kick(interaction, member: discord.Member, sebep: str = "Belirtilmedi"):
    error = await hierarchy_error(interaction, member)
    if error:
        return await respond(interaction, error, ephemeral=True)
    try:
        await member.kick(reason=sebep)
        await respond(interaction, f"👢 {member} sunucudan çıkarıldı.")
        await log_action(interaction.guild, "KICK", f"{member} • {sebep}")
    except discord.HTTPException:
        await respond(interaction, "Kick başarısız.", ephemeral=True)


@bot.tree.command(name="timeout", description="Üyeye timeout uygular.")
@app_commands.checks.has_permissions(moderate_members=True)
@app_commands.guild_only()
async def timeout(interaction, member: discord.Member, dakika: app_commands.Range[int, 1, 10080], sebep: str = "Belirtilmedi"):
    error = await hierarchy_error(interaction, member)
    if error:
        return await respond(interaction, error, ephemeral=True)
    try:
        await member.timeout(dt.timedelta(minutes= dakika), reason=sebep)
        await respond(interaction, f"⏱️ {member.mention} {dakika} dakika timeout aldı.")
        await log_action(interaction.guild, "TIMEOUT", f"{member} • {dakika} dakika • {sebep}")
    except discord.HTTPException:
        await respond(interaction, "Timeout başarısız.", ephemeral=True)


@bot.tree.command(name="untimeout", description="Timeout kaldırır.")
@app_commands.checks.has_permissions(moderate_members=True)
@app_commands.guild_only()
async def untimeout(interaction, member: discord.Member):
    error = await hierarchy_error(interaction, member)
    if error:
        return await respond(interaction, error, ephemeral=True)
    try:
        await member.timeout(None)
        await respond(interaction, f"✅ {member.mention} timeout kaldırıldı.")
        await log_action(interaction.guild, "UNTIMEOUT", str(member))
    except discord.HTTPException:
        await respond(interaction, "İşlem başarısız.", ephemeral=True)


@bot.tree.command(name="purge", description="Mesajları temizler.")
@app_commands.checks.has_permissions(manage_messages=True)
@app_commands.guild_only()
async def purge(interaction, miktar: app_commands.Range[int, 1, 100]):
    await interaction.response.defer(ephemeral=True)
    try:
        deleted = await interaction.channel.purge(limit=miktar)
        await interaction.followup.send(f"🧹 {len(deleted)} mesaj silindi.", ephemeral=True)
        await log_action(interaction.guild, "PURGE", f"{interaction.user} {len(deleted)} mesaj sildi.")
    except discord.HTTPException:
        await interaction.followup.send("Mesajlar temizlenemedi.", ephemeral=True)


@bot.tree.command(name="slowmode", description="Yavaş modu ayarlar.")
@app_commands.checks.has_permissions(manage_channels=True)
@app_commands.guild_only()
async def slowmode(interaction, saniye: app_commands.Range[int, 0, 21600]):
    try:
        await interaction.channel.edit(slowmode_delay=saniye)
        await respond(interaction, f"⏱️ Yavaş mod: {saniye} saniye.")
    except discord.HTTPException:
        await respond(interaction, "İşlem başarısız.", ephemeral=True)


@bot.tree.command(name="lock", description="Kanalı kilitler.")
@app_commands.checks.has_permissions(manage_channels=True)
@app_commands.guild_only()
async def lock(interaction):
    await interaction.channel.set_permissions(interaction.guild.default_role, send_messages=False)
    await respond(interaction, "🔒 Kanal kilitlendi.")
    await log_action(interaction.guild, "CHANNEL LOCK", str(interaction.channel))


@bot.tree.command(name="unlock", description="Kanalı açar.")
@app_commands.checks.has_permissions(manage_channels=True)
@app_commands.guild_only()
async def unlock(interaction):
    await interaction.channel.set_permissions(interaction.guild.default_role, send_messages=None)
    await respond(interaction, "🔓 Kanal açıldı.")
    await log_action(interaction.guild, "CHANNEL UNLOCK", str(interaction.channel))


# ================= WARNINGS =================

@bot.tree.command(name="uyar", description="Üyeye uyarı verir.")
@app_commands.checks.has_permissions(moderate_members=True)
@app_commands.guild_only()
async def uyar(interaction, member: discord.Member, sebep: str):
    error = await hierarchy_error(interaction, member)
    if error:
        return await respond(interaction, error, ephemeral=True)
    db.execute(
        "INSERT INTO warnings(guild_id,user_id,moderator_id,reason,created_at) VALUES(?,?,?,?,?)",
        (interaction.guild.id, member.id, interaction.user.id, sebep, utcnow().isoformat())
    )
    db.commit()
    await respond(interaction, f"⚠️ {member.mention} uyarıldı.")
    await log_action(interaction.guild, "WARNING", f"{member} • {sebep}")


@bot.tree.command(name="uyarilar", description="Üyenin son uyarılarını gösterir.")
@app_commands.checks.has_permissions(moderate_members=True)
@app_commands.guild_only()
async def uyarilar(interaction, member: discord.Member):
    rows = db.execute(
        "SELECT id,reason,moderator_id FROM warnings WHERE guild_id=? AND user_id=? ORDER BY id DESC LIMIT 10",
        (interaction.guild.id, member.id)
    ).fetchall()
    if not rows:
        return await respond(interaction, "Uyarı bulunamadı.", ephemeral=True)
    lines = [
        f"**#{r['id']}** {discord.utils.escape_markdown(r['reason'])} • <@{r['moderator_id']}>"
        for r in rows
    ]
    await respond(interaction, embed=make_embed("WARNINGS", "\n".join(lines)), ephemeral=True)


@bot.tree.command(name="uyarisil", description="Uyarıyı siler.")
@app_commands.checks.has_permissions(moderate_members=True)
@app_commands.guild_only()
async def uyarisil(interaction, uyari_id: int):
    cur = db.execute(
        "DELETE FROM warnings WHERE id=? AND guild_id=?",
        (uyari_id, interaction.guild.id)
    )
    db.commit()
    await respond(interaction, "🗑️ Uyarı silindi." if cur.rowcount else "Uyarı bulunamadı.", ephemeral=True)


# ================= SERVER TOOLS =================

@bot.tree.command(name="logkanal", description="Log kanalını ayarlar.")
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.guild_only()
async def logkanal(interaction, channel: discord.TextChannel):
    db.execute("""
        INSERT INTO settings(guild_id,log_channel_id) VALUES(?,?)
        ON CONFLICT(guild_id) DO UPDATE SET log_channel_id=excluded.log_channel_id
    """, (interaction.guild.id, channel.id))
    db.commit()
    await respond(interaction, f"📋 Log kanalı: {channel.mention}", ephemeral=True)


@bot.tree.command(name="duyuru", description="Duyuru gönderir.")
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.guild_only()
async def duyuru(interaction, mesaj: str):
    if len(mesaj) > 4000:
        return await respond(interaction, "Duyuru çok uzun.", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    await interaction.channel.send(
        embed=make_embed("SERVER ANNOUNCEMENT", mesaj),
        allowed_mentions=discord.AllowedMentions.none()
    )
    await interaction.followup.send("Duyuru yayınlandı.", ephemeral=True)


@bot.tree.command(name="rolver", description="Üyeye rol verir.")
@app_commands.checks.has_permissions(manage_roles=True)
@app_commands.guild_only()
async def rolver(interaction, member: discord.Member, role: discord.Role):
    error = await hierarchy_error(interaction, member)
    if error:
        return await respond(interaction, error, ephemeral=True)
    if role.is_default() or role.managed or role >= interaction.guild.me.top_role:
        return await respond(interaction, "Bu rol verilemez.", ephemeral=True)
    if interaction.user.id != interaction.guild.owner_id and role >= interaction.user.top_role:
        return await respond(interaction, "Bu rol senin rolüne eşit veya daha yüksek.", ephemeral=True)
    try:
        await member.add_roles(role, reason=f"Rol veren: {interaction.user}")
        await respond(interaction, f"✅ {role.mention} verildi.")
    except discord.HTTPException:
        await respond(interaction, "Rol verilemedi.", ephemeral=True)


@bot.tree.command(name="rolal", description="Üyeden rol alır.")
@app_commands.checks.has_permissions(manage_roles=True)
@app_commands.guild_only()
async def rolal(interaction, member: discord.Member, role: discord.Role):
    error = await hierarchy_error(interaction, member)
    if error:
        return await respond(interaction, error, ephemeral=True)
    if role.is_default() or role.managed or role >= interaction.guild.me.top_role:
        return await respond(interaction, "Bu rol alınamaz.", ephemeral=True)
    if interaction.user.id != interaction.guild.owner_id and role >= interaction.user.top_role:
        return await respond(interaction, "Bu rol senin rolüne eşit veya daha yüksek.", ephemeral=True)
    try:
        await member.remove_roles(role, reason=f"Rol alan: {interaction.user}")
        await respond(interaction, f"✅ {role.mention} alındı.")
    except discord.HTTPException:
        await respond(interaction, "Rol alınamadı.", ephemeral=True)


# ================= INFO / UTILITY =================

@bot.tree.command(name="ping", description="Bot gecikmesini gösterir.")
async def ping(interaction):
    await respond(interaction, embed=make_embed("PING", f"📡 {round(bot.latency * 1000)} ms"), ephemeral=True)


@bot.tree.command(name="botinfo", description="Bot bilgilerini gösterir.")
async def botinfo(interaction):
    desc = (
        f"**Bot:** {bot.user}\n**Sürüm:** {VERSION}\n"
        f"**Sunucular:** {len(bot.guilds)}\n**Ping:** {round(bot.latency * 1000)} ms\n"
        f"**Python:** {platform.python_version()}\n**discord.py:** {discord.__version__}"
    )
    await respond(interaction, embed=make_embed("BOT INFORMATION", desc), ephemeral=True)


@bot.tree.command(name="sunucu", description="Sunucu bilgilerini gösterir.")
@app_commands.guild_only()
async def sunucu(interaction):
    g = interaction.guild
    desc = (
        f"**İsim:** {g.name}\n**ID:** `{g.id}`\n**Üyeler:** {g.member_count}\n"
        f"**Kanallar:** {len(g.channels)}\n**Roller:** {len(g.roles)}\n**Sahip:** <@{g.owner_id}>"
    )
    await respond(interaction, embed=make_embed("SERVER INFORMATION", desc), ephemeral=True)


@bot.tree.command(name="kullanici", description="Kullanıcı bilgilerini gösterir.")
async def kullanici(interaction, member: Optional[discord.Member] = None):
    m = member or interaction.user
    desc = (
        f"**Kullanıcı:** {m}\n**ID:** `{m.id}`\n**Bot:** {'Evet' if m.bot else 'Hayır'}\n"
        f"**Oluşturulma:** {discord.utils.format_dt(m.created_at, 'F')}"
    )
    await respond(interaction, embed=make_embed("USER INFORMATION", desc), ephemeral=True)


@bot.tree.command(name="avatar", description="Kullanıcının avatarını gösterir.")
async def avatar(interaction, member: Optional[discord.Member] = None):
    m = member or interaction.user
    e = make_embed("USER AVATAR", m.mention)
    e.set_image(url=m.display_avatar.url)
    await respond(interaction, embed=e)


@bot.tree.command(name="zar", description="Zar atar.")
async def zar(interaction):
    await respond(interaction, f"🎲 **{random.randint(1, 6)}**")


@bot.tree.command(name="yazitura", description="Yazı tura atar.")
async def yazitura(interaction):
    await respond(interaction, f"🪙 **{random.choice(['Yazı', 'Tura'])}**")


@bot.tree.command(name="rastgele", description="Rastgele sayı üretir.")
async def rastgele(interaction, minimum: int, maximum: int):
    if minimum >= maximum:
        return await respond(interaction, "Minimum maksimumdan küçük olmalı.")
    if maximum - minimum > 1_000_000:
        return await respond(interaction, "Aralık çok büyük.")
    await respond(interaction, f"🎲 **{random.randint(minimum, maximum)}**")


@bot.tree.command(name="8ball", description="Soruna rastgele cevap verir.")
async def eightball(interaction, soru: str):
    answers = ["Kesinlikle!", "Bence evet.", "Olabilir.", "Zaman gösterecek.", "Pek sanmıyorum.", "Hayır.", "Kesinlikle hayır!"]
    await respond(interaction, embed=make_embed("MAGIC 8 BALL", f"**{soru}**\n🔮 {random.choice(answers)}"))


@bot.tree.command(name="anket", description="İki seçenekli anket oluşturur.")
@app_commands.guild_only()
async def anket(interaction, soru: str, secenek1: str, secenek2: str):
    if max(len(soru), len(secenek1), len(secenek2)) > 900:
        return await respond(interaction, "Anket metinleri çok uzun.", ephemeral=True)
    e = make_embed("POLL", f"**{soru}**\n\n🅰️ {secenek1}\n🅱️ {secenek2}")
    await interaction.response.send_message(embed=e)
    msg = await interaction.original_response()
    await msg.add_reaction("🅰️")
    await msg.add_reaction("🅱️")


@bot.tree.command(name="yardim", description="Komut kategorilerini gösterir.")
async def yardim(interaction):
    categories = {
        "🛡️ Koruma": "/guard, /guardekle, /guardcikar, /antispam, /antilink",
        "🔨 Moderasyon": "/ban, /kick, /timeout, /untimeout, /purge, /uyar, /uyarilar, /uyarisil",
        "🎫 Destek": "/ticketpanel",
        "⚙️ Sunucu": "/logkanal, /duyuru, /hosgeldin, /rolver, /rolal, /lock, /unlock, /slowmode",
        "📊 Bilgi": "/ping, /botinfo, /sunucu, /kullanici, /avatar, /istatistik",
        "🎲 Eğlence": "/zar, /yazitura, /rastgele, /8ball, /anket",
        "⏰ Araçlar": "/hatirlat"
    }
    e = make_embed("KOMUT MERKEZİ", "\n\n".join(f"**{k}**\n{v}" for k, v in categories.items()))
    await respond(interaction, embed=e, ephemeral=True)


# ================= OWNER =================

@bot.tree.command(name="bakim", description="Bakım modunu açar veya kapatır.")
@owner_only()
async def bakim(interaction):
    global MAINTENANCE_MODE
    MAINTENANCE_MODE = not MAINTENANCE_MODE
    await respond(interaction, f"⚙️ Bakım modu: **{'AÇIK' if MAINTENANCE_MODE else 'KAPALI'}**", ephemeral=True)


@bot.tree.command(name="istatistik", description="Bot istatistiklerini gösterir.")
async def istatistik(interaction):
    desc = (
        f"**Sunucular:** {len(bot.guilds)}\n"
        f"**Slash komutları:** {len(bot.tree.get_commands())}\n"
        f"**Uyarılar:** {db.execute('SELECT COUNT(*) FROM warnings').fetchone()[0]}\n"
        f"**Hatırlatmalar:** {db.execute('SELECT COUNT(*) FROM reminders').fetchone()[0]}\n"
        f"**Açık ticket:** {db.execute('SELECT COUNT(*) FROM tickets').fetchone()[0]}"
    )
    await respond(interaction, embed=make_embed("STATISTICS", desc), ephemeral=True)


# ================= ERROR HANDLING =================

@bot.tree.error
async def command_error(interaction, error):
    if isinstance(error, app_commands.MissingPermissions):
        message = "Bu komut için gerekli yetkin yok."
    elif isinstance(error, app_commands.BotMissingPermissions):
        message = "Botun gerekli yetkileri yok."
    elif isinstance(error, app_commands.CheckFailure):
        message = "Bu komutu kullanamazsın."
    elif isinstance(error, app_commands.TransformerError):
        message = "Geçersiz parametre."
    elif isinstance(error, app_commands.CommandOnCooldown):
        message = f"Çok hızlı kullanıyorsun. {error.retry_after:.1f} saniye bekle."
    else:
        logger.error(
            "Komut hatası: %s",
            error,
            exc_info=(type(error), error, error.__traceback__)
        )
        message = "Beklenmeyen hata oluştu."
    try:
        await respond(interaction, message, ephemeral=True)
    except discord.HTTPException:
        pass


# ================= START =================

if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("Bot tokeni bulunamadı.")

    logger.info("=" * 45)
    logger.info("KRYZETH V%s STARTING", VERSION)
    logger.info("=" * 45)

    try:
        bot.run(TOKEN)
    finally:
        db.close()

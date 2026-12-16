"""
KRYZETH SYSTEM V6.1.0 | ULTIMATE EDITION (ASYNC / AIOSQLITE)
Python 3.10+ | discord.py 2.4+ | aiosqlite
Kurulum: pip install -U discord.py aiosqlite
"""

import os
import re
import asyncio
import logging
import random
import aiosqlite
import datetime as dt
import platform
from collections import defaultdict, deque
from typing import Optional

import discord
from discord.ext import commands, tasks
from discord import app_commands

# ================= CONFIG =================

TOKEN = "BOT_TOKEN_HERE"
OWNER_ID = 1554111825329659996
VERSION = "6.1.0"
PURPLE = discord.Color.from_rgb(120, 65, 220)
GOLD = discord.Color.from_rgb(245, 190, 50)
GREEN = discord.Color.from_rgb(45, 200, 110)
RED = discord.Color.from_rgb(220, 60, 60)
DB_PATH = "kryzeth.db"
MAINTENANCE_MODE = False
CURRENCY = "KRY"

SPAM_LIMIT = 6
SPAM_WINDOW = 8
SPAM_TIMEOUT_MINUTES = 2
XP_COOLDOWN = 20

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
)
logger = logging.getLogger("KRYZETH")

# ================= DATABASE (AIOSQLITE) =================

db: Optional[aiosqlite.Connection] = None


def get_db() -> aiosqlite.Connection:
    if db is None:
        raise RuntimeError("Veritabanı bağlantısı henüz başlatılmadı.")
    return db


async def init_db():
    global db
    conn = await aiosqlite.connect(DB_PATH)
    conn.row_factory = aiosqlite.Row
    await conn.execute("PRAGMA journal_mode=WAL")
    await conn.execute("PRAGMA foreign_keys=ON")

    await conn.executescript("""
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
        welcome_message TEXT,
        autorole_id INTEGER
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
    CREATE TABLE IF NOT EXISTS economy (
        guild_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        balance INTEGER NOT NULL DEFAULT 0,
        last_daily TEXT,
        last_work TEXT,
        last_rob TEXT,
        PRIMARY KEY(guild_id, user_id)
    );
    CREATE TABLE IF NOT EXISTS levels (
        guild_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        xp INTEGER NOT NULL DEFAULT 0,
        level INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY(guild_id, user_id)
    );
    CREATE TABLE IF NOT EXISTS role_panels (
        message_id INTEGER PRIMARY KEY,
        guild_id INTEGER NOT NULL,
        role_id INTEGER NOT NULL
    );
    """)
    await conn.commit()

    migrations = [
        "ALTER TABLE settings ADD COLUMN autorole_id INTEGER",
        "ALTER TABLE economy ADD COLUMN last_rob TEXT",
    ]
    for sql in migrations:
        try:
            await conn.execute(sql)
            await conn.commit()
        except aiosqlite.OperationalError:
            pass

    db = conn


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
    conn = get_db()
    async with conn.execute(
        "SELECT log_channel_id FROM settings WHERE guild_id=?",
        (guild.id,)
    ) as cursor:
        row = await cursor.fetchone()
    if not row or not row["log_channel_id"]:
        return None
    return guild.get_channel(row["log_channel_id"])


async def log_action(guild, title, description, color=PURPLE):
    channel = await get_log_channel(guild)
    if channel:
        try:
            await channel.send(
                embed=make_embed(title, description, color=color),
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
xp_cooldowns = {}


class KryzethBot(commands.Bot):
    async def setup_hook(self):
        await init_db()
        await self.tree.sync()
        self.add_view(TicketPanelView())
        self.add_view(TicketControlView())
        self.add_view(RolePanelView())
        reminder_worker.start()
        logger.info("Asenkron veritabanı başlatıldı, komutlar ve görünümler senkronize edildi.")

    async def on_ready(self):
        logger.info(
            "KRYZETH V%s ONLINE | %s | %s sunucu",
            VERSION, self.user, len(self.guilds)
        )
        await self.change_presence(
            activity=discord.Activity(
                type=discord.ActivityType.watching,
                name=f"sahibim @veyronssx • V{VERSION}"
            )
        )

    async def close(self):
        if reminder_worker.is_running():
            reminder_worker.cancel()
        if db:
            await db.close()
        await super().close()


bot = KryzethBot(
    command_prefix="!",
    intents=intents,
    owner_id=OWNER_ID
)


async def global_check(interaction):
    if MAINTENANCE_MODE and interaction.user.id != OWNER_ID:
        await respond(interaction, "Kryzeth şu anda bakım modunda.", ephemeral=True)
        return False
    return True


bot.tree.interaction_check = global_check


# ================= MESSAGE LOGS =================

@bot.event
async def on_message_delete(message):
    if message.author.bot or not message.guild or not message.content:
        return
    content = discord.utils.escape_markdown(message.content[:1000])
    await log_action(
        message.guild,
        "MESAJ SİLİNDİ",
        f"**Kullanıcı:** {message.author.mention} (`{message.author.id}`)\n"
        f"**Kanal:** {message.channel.mention}\n"
        f"**İçerik:** {content}",
        color=RED
    )


@bot.event
async def on_message_edit(before, after):
    if before.author.bot or not before.guild or before.content == after.content:
        return
    old_c = discord.utils.escape_markdown(before.content[:500])
    new_c = discord.utils.escape_markdown(after.content[:500])
    await log_action(
        before.guild,
        "MESAJ DÜZENLENDİ",
        f"**Kullanıcı:** {before.author.mention}\n"
        f"**Kanal:** {before.channel.mention}\n"
        f"**Eski:** {old_c}\n"
        f"**Yeni:** {new_c}",
        color=GOLD
    )


# ================= GUARD & AUTOROLE & WELCOME =================

async def guard_check(member):
    guild = member.guild
    if not member.bot:
        return

    conn = get_db()
    async with conn.execute(
        "SELECT enabled FROM guard_settings WHERE guild_id=?",
        (guild.id,)
    ) as cursor:
        row = await cursor.fetchone()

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
            f"Yeni bot: {member} (`{member.id}`). Davet eden doğrulanamadı.",
            color=GOLD
        )
        return

    async with conn.execute(
        "SELECT 1 FROM guard_trusted WHERE guild_id=? AND user_id=?",
        (guild.id, inviter.id)
    ) as cursor:
        trusted = await cursor.fetchone()

    if inviter.id in (guild.owner_id, OWNER_ID) or trusted:
        await log_action(
            guild, "GUARD APPROVED",
            f"{member} botunu {inviter} ekledi. İşlem izinli.",
            color=GREEN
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
        f"**Bot çıkarıldı:** {'Evet' if removed else 'Hayır'}",
        color=RED
    )


@bot.event
async def on_member_join(member):
    if member.bot:
        await guard_check(member)
        return

    conn = get_db()
    async with conn.execute(
        "SELECT welcome_channel_id, welcome_message, autorole_id FROM settings WHERE guild_id=?",
        (member.guild.id,)
    ) as cursor:
        row = await cursor.fetchone()

    if not row:
        return

    if row["autorole_id"]:
        role = member.guild.get_role(row["autorole_id"])
        if role and member.guild.me and role < member.guild.me.top_role:
            try:
                await member.add_roles(role, reason="Kryzeth Oto-Rol")
            except discord.HTTPException:
                logger.exception("Oto-rol verilemedi")

    if row["welcome_channel_id"]:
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
    conn = get_db()
    await conn.execute("""
        INSERT INTO guard_settings(guild_id, enabled) VALUES(?,?)
        ON CONFLICT(guild_id) DO UPDATE SET enabled=excluded.enabled
    """, (interaction.guild.id, int(durum)))
    await conn.commit()
    await respond(
        interaction,
        embed=make_embed("KRYZETH GUARD", f"Durum: **{'AKTİF 🛡️' if durum else 'KAPALI'}**"),
        ephemeral=True
    )


@bot.tree.command(name="guardekle", description="Guard güvenilir listesine kullanıcı ekler.")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.guild_only()
async def guardekle(interaction, member: discord.Member):
    conn = get_db()
    await conn.execute("INSERT OR IGNORE INTO guard_trusted VALUES(?,?)",
                       (interaction.guild.id, member.id))
    await conn.commit()
    await respond(interaction, f"✅ {member.mention} güvenilir listeye eklendi.", ephemeral=True)


@bot.tree.command(name="guardcikar", description="Guard güvenilir listesinden kullanıcı çıkarır.")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.guild_only()
async def guardcikar(interaction, member: discord.Member):
    conn = get_db()
    await conn.execute("DELETE FROM guard_trusted WHERE guild_id=? AND user_id=?",
                       (interaction.guild.id, member.id))
    await conn.commit()
    await respond(interaction, f"🗑️ {member.mention} güvenilir listeden çıkarıldı.", ephemeral=True)


# ================= ANTI-SPAM / ANTI-LINK / XP SYSTEM =================

URL_PATTERN = re.compile(r"(https?://|www\.|discord\.gg/)", re.IGNORECASE)


async def add_xp(message):
    now = dt.datetime.now().timestamp()
    key = (message.guild.id, message.author.id)
    if now - xp_cooldowns.get(key, 0) < XP_COOLDOWN:
        return
    xp_cooldowns[key] = now

    conn = get_db()
    gain = random.randint(15, 25)
    async with conn.execute(
        "SELECT xp, level FROM levels WHERE guild_id=? AND user_id=?",
        key
    ) as cursor:
        row = await cursor.fetchone()

    if not row:
        await conn.execute("INSERT INTO levels VALUES(?,?,?,1)", (message.guild.id, message.author.id, gain))
        await conn.commit()
        return

    new_xp = row["xp"] + gain
    cur_level = row["level"]
    needed_xp = cur_level * 100

    if new_xp >= needed_xp:
        new_level = cur_level + 1
        new_xp -= needed_xp
        await conn.execute(
            "UPDATE levels SET xp=?, level=? WHERE guild_id=? AND user_id=?",
            (new_xp, new_level, message.guild.id, message.author.id)
        )
        await conn.commit()
        try:
            await message.channel.send(
                f"🎉 Tebrikler {message.author.mention}! **Seviye {new_level}** oldun!",
                delete_after=8,
                allowed_mentions=discord.AllowedMentions(users=True)
            )
        except discord.HTTPException:
            pass
    else:
        await conn.execute(
            "UPDATE levels SET xp=? WHERE guild_id=? AND user_id=?",
            (new_xp, message.guild.id, message.author.id)
        )
        await conn.commit()


@bot.event
async def on_message(message):
    if message.author.bot or not message.guild:
        return

    conn = get_db()
    async with conn.execute(
        "SELECT anti_spam, anti_link FROM protection_settings WHERE guild_id=?",
        (message.guild.id,)
    ) as cursor:
        row = await cursor.fetchone()

    if row:
        protected = message.author.guild_permissions.administrator or message.author.id == message.guild.owner_id

        if not protected and row["anti_link"] and URL_PATTERN.search(message.content):
            try:
                await message.delete()
                await message.channel.send(
                    f"{message.author.mention}, bu kanalda bağlantı paylaşımı kapalı.",
                    delete_after=5,
                    allowed_mentions=discord.AllowedMentions(users=True)
                )
                await log_action(message.guild, "ANTI-LINK", f"{message.author} bağlantı mesajı kaldırıldı.", color=GOLD)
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
                        f"{message.author} otomatik olarak {SPAM_TIMEOUT_MINUTES} dakika susturuldu.",
                        color=RED
                    )
                    await message.channel.send(
                        f"🛡️ {message.author.mention} spam nedeniyle geçici olarak susturuldu.",
                        delete_after=6,
                        allowed_mentions=discord.AllowedMentions(users=True)
                    )
                except discord.HTTPException:
                    logger.exception("Anti-spam timeout uygulanamadı")
                return

    await add_xp(message)
    await bot.process_commands(message)


async def set_protection(guild_id, field, enabled):
    if field not in ("anti_spam", "anti_link"):
        raise ValueError("Geçersiz koruma alanı")
    conn = get_db()
    await conn.execute(f"""
        INSERT INTO protection_settings(guild_id, {field}) VALUES(?,?)
        ON CONFLICT(guild_id) DO UPDATE SET {field}=excluded.{field}
    """, (guild_id, int(enabled)))
    await conn.commit()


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


# ================= LEVEL SYSTEM COMMANDS =================

@bot.tree.command(name="seviye", description="Kendi seviyeni veya başka bir üyenin seviyesini gösterir.")
@app_commands.guild_only()
async def seviye(interaction, member: Optional[discord.Member] = None):
    m = member or interaction.user
    conn = get_db()
    async with conn.execute(
        "SELECT xp, level FROM levels WHERE guild_id=? AND user_id=?",
        (interaction.guild.id, m.id)
    ) as cursor:
        row = await cursor.fetchone()

    xp = row["xp"] if row else 0
    lvl = row["level"] if row else 1
    needed = lvl * 100
    bar_filled = max(0, min(10, int((xp / needed) * 10)))
    bar = "🟣" * bar_filled + "⚫" * (10 - bar_filled)

    desc = (
        f"**Üye:** {m.mention}\n"
        f"**Seviye:** `{lvl}`\n"
        f"**XP:** `{xp} / {needed}`\n"
        f"{bar}"
    )
    await respond(interaction, embed=make_embed("SEVİYE KARTI", desc))


@bot.tree.command(name="siralama", description="Sunucudaki en yüksek seviyeli 10 üyeyi listeler.")
@app_commands.guild_only()
async def siralama(interaction):
    conn = get_db()
    async with conn.execute(
        "SELECT user_id, level, xp FROM levels WHERE guild_id=? ORDER BY level DESC, xp DESC LIMIT 10",
        (interaction.guild.id,)
    ) as cursor:
        rows = await cursor.fetchall()

    if not rows:
        return await respond(interaction, "Henüz seviye verisi yok.", ephemeral=True)
    lines = [
        f"**#{i+1}** <@{r['user_id']}> • Seviye **{r['level']}** (`{r['xp']} XP`)"
        for i, r in enumerate(rows)
    ]
    await respond(interaction, embed=make_embed("SEVİYE LİDERLİK TABLOSU", "\n".join(lines)))


# ================= ECONOMY SYSTEM =================

async def get_balance(guild_id, user_id):
    conn = get_db()
    await conn.execute(
        "INSERT OR IGNORE INTO economy(guild_id, user_id, balance) VALUES(?,?,0)",
        (guild_id, user_id)
    )
    await conn.commit()
    async with conn.execute(
        "SELECT * FROM economy WHERE guild_id=? AND user_id=?",
        (guild_id, user_id)
    ) as cursor:
        return await cursor.fetchone()


@bot.tree.command(name="bakiye", description="Cüzdanındaki bakiyeyi gösterir.")
@app_commands.guild_only()
async def bakiye(interaction, member: Optional[discord.Member] = None):
    m = member or interaction.user
    row = await get_balance(interaction.guild.id, m.id)
    await respond(
        interaction,
        embed=make_embed("CÜZDAN", f"**Üye:** {m.mention}\n**Bakiye:** `{row['balance']:,} {CURRENCY}`", color=GOLD)
    )


@bot.tree.command(name="gunluk", description="24 saatte bir günlük ödülünü alırsın.")
@app_commands.guild_only()
async def gunluk(interaction):
    conn = get_db()
    row = await get_balance(interaction.guild.id, interaction.user.id)
    now = utcnow()
    if row["last_daily"]:
        last = dt.datetime.fromisoformat(row["last_daily"])
        diff = (now - last).total_seconds()
        if diff < 86400:
            rem = int(86400 - diff)
            hours, minutes = divmod(rem // 60, 60)
            return await respond(interaction, f"⏳ Günlük ödülünü zaten aldın. **{hours} saat {minutes} dakika** sonra tekrar dene.", ephemeral=True)

    reward = random.randint(250, 500)
    await conn.execute(
        "UPDATE economy SET balance=balance+?, last_daily=? WHERE guild_id=? AND user_id=?",
        (reward, now.isoformat(), interaction.guild.id, interaction.user.id)
    )
    await conn.commit()
    await respond(interaction, embed=make_embed("GÜNLÜK ÖDÜL", f"💰 Cüzdanına **{reward} {CURRENCY}** eklendi!", color=GREEN))


@bot.tree.command(name="calis", description="Saatlik çalışarak para kazanırsın.")
@app_commands.guild_only()
async def calis(interaction):
    conn = get_db()
    row = await get_balance(interaction.guild.id, interaction.user.id)
    now = utcnow()
    if row["last_work"]:
        last = dt.datetime.fromisoformat(row["last_work"])
        diff = (now - last).total_seconds()
        if diff < 3600:
            mins = int((3600 - diff) // 60) + 1
            return await respond(interaction, f"⏳ Dinlenmen gerekiyor. **{mins} dakika** sonra tekrar çalışabilirsin.", ephemeral=True)

    jobs = [
        "Sunucu güvenliğini sağladın ve",
        "Kod yazarak bir hata ayıkladın ve",
        "Kripto madenciliği yaptın ve",
        "Ticaret kervanına eşlik ettin ve"
    ]
    earned = random.randint(80, 200)
    await conn.execute(
        "UPDATE economy SET balance=balance+?, last_work=? WHERE guild_id=? AND user_id=?",
        (earned, now.isoformat(), interaction.guild.id, interaction.user.id)
    )
    await conn.commit()
    await respond(interaction, embed=make_embed("ÇALIŞMA SONUCU", f"💼 {random.choice(jobs)} **{earned} {CURRENCY}** kazandın!", color=GREEN))


@bot.tree.command(name="soygun", description="Başka bir üyeden riskli soygun dener (2 saat bekleme).")
@app_commands.guild_only()
async def soygun(interaction, target: discord.Member):
    if target.bot or target.id == interaction.user.id:
        return await respond(interaction, "Geçersiz hedef.", ephemeral=True)

    conn = get_db()
    robber = await get_balance(interaction.guild.id, interaction.user.id)
    victim = await get_balance(interaction.guild.id, target.id)
    now = utcnow()

    if robber["last_rob"]:
        last = dt.datetime.fromisoformat(robber["last_rob"])
        diff = (now - last).total_seconds()
        if diff < 7200:
            rem = int(7200 - diff)
            hours, mins = divmod(rem // 60, 60)
            return await respond(interaction, f"⏳ Soygun için **{hours} saat {mins} dakika** beklemelisin.", ephemeral=True)

    if victim["balance"] < 150:
        return await respond(interaction, "Hedefin cüzdanında soymaya değecek kadar bakiye yok (en az 150 KRY).", ephemeral=True)

    await conn.execute(
        "UPDATE economy SET last_rob=? WHERE guild_id=? AND user_id=?",
        (now.isoformat(), interaction.guild.id, interaction.user.id)
    )

    if random.random() < 0.45:
        max_steal = max(50, int(victim["balance"] * 0.25))
        stolen = random.randint(50, min(max_steal, victim["balance"]))
        await conn.execute(
            "UPDATE economy SET balance=balance-? WHERE guild_id=? AND user_id=? AND balance>=?",
            (stolen, interaction.guild.id, target.id, stolen)
        )
        await conn.execute(
            "UPDATE economy SET balance=balance+? WHERE guild_id=? AND user_id=?",
            (stolen, interaction.guild.id, interaction.user.id)
        )
        await conn.commit()
        await respond(
            interaction,
            embed=make_embed("SOYGUN BAŞARILI", f"🥷 {interaction.user.mention}, {target.mention} üyesinden **{stolen:,} {CURRENCY}** çaldı!", color=GREEN)
        )
    else:
        fine = min(robber["balance"], random.randint(60, 180))
        if fine > 0:
            await conn.execute(
                "UPDATE economy SET balance=balance-? WHERE guild_id=? AND user_id=? AND balance>=?",
                (fine, interaction.guild.id, interaction.user.id, fine)
            )
        await conn.commit()
        await respond(
            interaction,
            embed=make_embed("YAKALANDIN!", f"🚨 Soygun başarısız oldu! Cezai işlem: **`{fine:,} {CURRENCY}`**", color=RED)
        )


@bot.tree.command(name="gonder", description="Başka bir üyeye para transfer edersin.")
@app_commands.guild_only()
async def gonder(interaction, member: discord.Member, miktar: app_commands.Range[int, 1, 10_000_000]):
    if member.bot or member.id == interaction.user.id:
        return await respond(interaction, "Geçersiz alıcı.", ephemeral=True)
    conn = get_db()
    sender = await get_balance(interaction.guild.id, interaction.user.id)
    if sender["balance"] < miktar:
        return await respond(interaction, "Yetersiz bakiye.", ephemeral=True)

    await get_balance(interaction.guild.id, member.id)
    cur = await conn.execute(
        "UPDATE economy SET balance=balance-? WHERE guild_id=? AND user_id=? AND balance>=?",
        (miktar, interaction.guild.id, interaction.user.id, miktar)
    )
    if cur.rowcount == 0:
        return await respond(interaction, "Yetersiz bakiye.", ephemeral=True)
    await conn.execute(
        "UPDATE economy SET balance=balance+? WHERE guild_id=? AND user_id=?",
        (miktar, interaction.guild.id, member.id)
    )
    await conn.commit()
    await respond(
        interaction,
        embed=make_embed("TRANSFER BAŞARILI", f"💸 {interaction.user.mention} ➡️ {member.mention}\n**Tutar:** `{miktar:,} {CURRENCY}`", color=GREEN)
    )


@bot.tree.command(name="ekonomiduzenle", description="Bir üyenin bakiyesini düzenler (Yönetici).")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.guild_only()
async def ekonomiduzenle(
    interaction,
    member: discord.Member,
    islem: str,
    miktar: app_commands.Range[int, 0, 100_000_000]
):
    conn = get_db()
    await get_balance(interaction.guild.id, member.id)
    choice = islem.lower()

    if choice == "ekle":
        await conn.execute(
            "UPDATE economy SET balance=balance+? WHERE guild_id=? AND user_id=?",
            (miktar, interaction.guild.id, member.id)
        )
    elif choice == "cikar":
        await conn.execute(
            "UPDATE economy SET balance=MAX(0, balance-?) WHERE guild_id=? AND user_id=?",
            (miktar, interaction.guild.id, member.id)
        )
    elif choice == "ayarla":
        await conn.execute(
            "UPDATE economy SET balance=? WHERE guild_id=? AND user_id=?",
            (miktar, interaction.guild.id, member.id)
        )
    else:
        return await respond(interaction, "Geçersiz işlem. Şunlardan birini seç: `ekle`, `cikar`, `ayarla`.", ephemeral=True)

    await conn.commit()
    updated = await get_balance(interaction.guild.id, member.id)
    await respond(
        interaction,
        f"💰 {member.mention} bakiyesi güncellendi (`{choice}`: `{miktar:,}`). Yeni bakiye: **`{updated['balance']:,} {CURRENCY}`**",
        ephemeral=True
    )


@ekonomiduzenle.autocomplete("islem")
async def islem_autocomplete(interaction: discord.Interaction, current: str):
    options = [
        app_commands.Choice(name="Ekle (+)", value="ekle"),
        app_commands.Choice(name="Çıkar (-)", value="cikar"),
        app_commands.Choice(name="Sıfırla / Ayarla (=)", value="ayarla"),
    ]
    return [o for o in options if current.lower() in o.name.lower() or current.lower() in o.value.lower()]


@bot.tree.command(name="zenginler", description="Sunucudaki en zengin 10 üyeyi gösterir.")
@app_commands.guild_only()
async def zenginler(interaction):
    conn = get_db()
    async with conn.execute(
        "SELECT user_id, balance FROM economy WHERE guild_id=? ORDER BY balance DESC LIMIT 10",
        (interaction.guild.id,)
    ) as cursor:
        rows = await cursor.fetchall()

    if not rows:
        return await respond(interaction, "Henüz ekonomi kaydı yok.", ephemeral=True)
    lines = [
        f"**#{i+1}** <@{r['user_id']}> • `{r['balance']:,} {CURRENCY}`"
        for i, r in enumerate(rows)
    ]
    await respond(interaction, embed=make_embed("EN ZENGİNLER LİSTESİ", "\n".join(lines), color=GOLD))


# ================= BUTTON ROLE PANEL =================

class RolePanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Rolü Al / Bırak",
        style=discord.ButtonStyle.success,
        emoji="🎭",
        custom_id="kryzeth:rolepanel:toggle"
    )
    async def toggle_role(self, interaction: discord.Interaction, button: discord.ui.Button):
        conn = get_db()
        async with conn.execute(
            "SELECT role_id FROM role_panels WHERE message_id=?",
            (interaction.message.id,)
        ) as cursor:
            row = await cursor.fetchone()

        if not row:
            return await respond(interaction, "Bu panel veritabanında bulunamadı.", ephemeral=True)

        role = interaction.guild.get_role(row["role_id"])
        if not role:
            return await respond(interaction, "Atanacak rol sunucuda bulunamadı.", ephemeral=True)

        try:
            if role in interaction.user.roles:
                await interaction.user.remove_roles(role, reason="Kryzeth Rol Paneli")
                await respond(interaction, f"➖ {role.mention} rolü üzerinizden alındı.", ephemeral=True)
            else:
                await interaction.user.add_roles(role, reason="Kryzeth Rol Paneli")
                await respond(interaction, f"➕ {role.mention} rolü üzerinize verildi.", ephemeral=True)
        except discord.HTTPException:
            await respond(interaction, "Rol işlemi başarısız. Botun rol yetkisini kontrol edin.", ephemeral=True)


@bot.tree.command(name="rolpanel", description="Butona basınca rol veren bir panel oluşturur.")
@app_commands.checks.has_permissions(manage_roles=True)
@app_commands.guild_only()
async def rolpanel(
    interaction,
    role: discord.Role,
    baslik: str = "ROL ALMA PANELİ",
    aciklama: str = "Aşağıdaki butona tıklayarak rolü alabilir veya bırakabilirsiniz."
):
    if role.is_default() or role.managed or role >= interaction.guild.me.top_role:
        return await respond(interaction, "Bu rol panel için kullanılamaz.", ephemeral=True)

    await interaction.response.send_message(
        embed=make_embed(baslik, f"{aciklama}\n\n**Hedef Rol:** {role.mention}"),
        view=RolePanelView()
    )
    msg = await interaction.original_response()
    conn = get_db()
    await conn.execute("INSERT INTO role_panels VALUES(?,?,?)", (msg.id, interaction.guild.id, role.id))
    await conn.commit()


# ================= GIVEAWAY SYSTEM =================

@bot.tree.command(name="cekilis", description="Süreli çekiliş başlatır.")
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.guild_only()
async def cekilis(interaction, dakika: app_commands.Range[int, 1, 10080], odul: str):
    end_time = utcnow() + dt.timedelta(minutes=dakika)
    ts = int(end_time.timestamp())
    embed = make_embed(
        "🎉 ÇEKİLİŞ BAŞLADI!",
        f"**Ödül:** {odul}\n"
        f"**Başlatan:** {interaction.user.mention}\n"
        f"**Bitiş:** <t:{ts}:R> (<t:{ts}:F>)\n\n"
        "Katılmak için 🎉 tepkisine tıkla!",
        color=GOLD
    )
    await interaction.response.send_message(embed=embed)
    msg = await interaction.original_response()
    await msg.add_reaction("🎉")

    await asyncio.sleep(dakika * 60)

    try:
        msg = await interaction.channel.fetch_message(msg.id)
    except discord.HTTPException:
        return

    reaction = discord.utils.get(msg.reactions, emoji="🎉")
    users = []
    if reaction:
        async for user in reaction.users():
            if not user.bot:
                users.append(user)

    if not users:
        await interaction.channel.send(
            embed=make_embed("ÇEKİLİŞ SONA ERDİ", f"**Ödül:** {odul}\nYeterli katılım olmadığı için kazanan seçilemedi.", color=RED)
        )
        return

    winner = random.choice(users)
    await interaction.channel.send(
        content=winner.mention,
        embed=make_embed("🎊 ÇEKİLİŞ KAZANANI!", f"**Ödül:** {odul}\n**Kazanan:** {winner.mention}\nTebrikler!", color=GREEN)
    )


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

        conn = get_db()
        async with conn.execute(
            "SELECT channel_id FROM tickets WHERE guild_id=? AND opener_id=?",
            (guild.id, interaction.user.id)
        ) as cursor:
            existing = await cursor.fetchone()

        if existing:
            channel = guild.get_channel(existing["channel_id"])
            if channel:
                return await respond(interaction, f"Açık talebin zaten var: {channel.mention}", ephemeral=True)
            await conn.execute("DELETE FROM tickets WHERE channel_id=?", (existing["channel_id"],))
            await conn.commit()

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
            await conn.execute(
                "INSERT INTO tickets VALUES(?,?,?,?)",
                (channel.id, guild.id, interaction.user.id, utcnow().isoformat())
            )
            await conn.commit()
            await channel.send(
                content=interaction.user.mention,
                embed=make_embed("SUPPORT TICKET", "Destek talebin açıldı. Yetkili ekibin seninle ilgilenecek."),
                view=TicketControlView(),
                allowed_mentions=discord.AllowedMentions(users=True)
            )
            await respond(interaction, f"🎫 Ticket oluşturuldu: {channel.mention}", ephemeral=True)
            await log_action(guild, "TICKET OPENED", f"{interaction.user} bir ticket açtı: {channel.mention}", color=GREEN)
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
        conn = get_db()
        async with conn.execute(
            "SELECT opener_id FROM tickets WHERE channel_id=?",
            (interaction.channel_id,)
        ) as cursor:
            row = await cursor.fetchone()

        if not row:
            return await respond(interaction, "Bu kanal kayıtlı bir ticket değil.", ephemeral=True)

        if interaction.user.id != row["opener_id"] and not interaction.user.guild_permissions.manage_channels:
            return await respond(interaction, "Bu ticket'ı kapatma yetkin yok.", ephemeral=True)

        await respond(interaction, "🔒 Ticket 5 saniye içinde kapatılacak.", ephemeral=True)
        await log_action(interaction.guild, "TICKET CLOSED", f"{interaction.channel} • Kapatan: {interaction.user}", color=RED)
        await asyncio.sleep(5)
        await conn.execute("DELETE FROM tickets WHERE channel_id=?", (interaction.channel_id,))
        await conn.commit()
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


# ================= WELCOME & AUTOROLE CONFIG =================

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
    conn = get_db()
    await conn.execute("""
        INSERT INTO settings(guild_id, welcome_channel_id, welcome_message)
        VALUES(?,?,?)
        ON CONFLICT(guild_id) DO UPDATE SET
        welcome_channel_id=excluded.welcome_channel_id,
        welcome_message=excluded.welcome_message
    """, (interaction.guild.id, channel.id, mesaj))
    await conn.commit()
    await respond(interaction, f"👋 Hoş geldin mesajı {channel.mention} kanalına ayarlandı.", ephemeral=True)


@bot.tree.command(name="otorol", description="Sunucuya yeni katılanlara verilecek otomatik rolü ayarlar.")
@app_commands.checks.has_permissions(manage_roles=True)
@app_commands.guild_only()
async def otorol(interaction, role: Optional[discord.Role] = None):
    if role and (role.is_default() or role.managed or role >= interaction.guild.me.top_role):
        return await respond(interaction, "Bu rol oto-rol olarak ayarlanamaz.", ephemeral=True)

    conn = get_db()
    role_id = role.id if role else None
    await conn.execute("""
        INSERT INTO settings(guild_id, autorole_id) VALUES(?,?)
        ON CONFLICT(guild_id) DO UPDATE SET autorole_id=excluded.autorole_id
    """, (interaction.guild.id, role_id))
    await conn.commit()

    if role:
        await respond(interaction, f"✅ Oto-rol {role.mention} olarak ayarlandı.", ephemeral=True)
    else:
        await respond(interaction, "🗑️ Oto-rol kapatıldı.", ephemeral=True)


# ================= REMINDERS =================

@tasks.loop(seconds=15)
async def reminder_worker():
    conn = get_db()
    async with conn.execute(
        "SELECT * FROM reminders WHERE due_at<=?",
        (utcnow().isoformat(),)
    ) as cursor:
        due = await cursor.fetchall()

    for item in due:
        channel = bot.get_channel(item["channel_id"])
        if channel is None:
            try:
                channel = await bot.fetch_channel(item["channel_id"])
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                await conn.execute("DELETE FROM reminders WHERE id=?", (item["id"],))
                await conn.commit()
                continue
        try:
            await channel.send(
                f"<@{item['user_id']}> ⏰ Hatırlatman: **{item['message']}**",
                allowed_mentions=discord.AllowedMentions(users=True)
            )
            await conn.execute("DELETE FROM reminders WHERE id=?", (item["id"],))
            await conn.commit()
        except discord.HTTPException:
            logger.exception("Hatırlatma gönderilemedi")


@reminder_worker.before_loop
async def before_reminder_worker():
    await bot.wait_until_ready()


@bot.tree.command(name="hatirlat", description="Hatırlatma oluşturur.")
async def hatirlat(interaction, dakika: app_commands.Range[int, 1, 10080], mesaj: str):
    if len(mesaj) > 1000:
        return await respond(interaction, "Mesaj en fazla 1000 karakter olabilir.", ephemeral=True)
    conn = get_db()
    due = (utcnow() + dt.timedelta(minutes=dakika)).isoformat()
    await conn.execute(
        "INSERT INTO reminders(user_id,channel_id,message,due_at) VALUES(?,?,?,?)",
        (interaction.user.id, interaction.channel_id, mesaj, due)
    )
    await conn.commit()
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
        await log_action(interaction.guild, "BAN", f"{member} • {sebep}", color=RED)
    except discord.HTTPException:
        await respond(interaction, "Ban başarısız.", ephemeral=True)


@bot.tree.command(name="unban", description="Kullanıcı ID'si ile yasağı kaldırır.")
@app_commands.checks.has_permissions(ban_members=True)
@app_commands.guild_only()
async def unban(interaction, kullanici_id: str, sebep: str = "Belirtilmedi"):
    try:
        uid = int(kullanici_id)
        user = await bot.fetch_user(uid)
        await interaction.guild.unban(user, reason=sebep)
        await respond(interaction, f"🕊️ **{user}** yasağı kaldırıldı.")
        await log_action(interaction.guild, "UNBAN", f"{user} (`{uid}`) • {sebep}", color=GREEN)
    except ValueError:
        await respond(interaction, "Geçerli bir sayısal ID girmelisin.", ephemeral=True)
    except discord.NotFound:
        await respond(interaction, "Bu kullanıcı yasaklı listesinde bulunamadı.", ephemeral=True)
    except discord.HTTPException:
        await respond(interaction, "Unban işlemi başarısız.", ephemeral=True)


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
        await log_action(interaction.guild, "KICK", f"{member} • {sebep}", color=RED)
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
        await member.timeout(dt.timedelta(minutes=dakika), reason=sebep)
        await respond(interaction, f"⏱️ {member.mention} {dakika} dakika timeout aldı.")
        await log_action(interaction.guild, "TIMEOUT", f"{member} • {dakika} dakika • {sebep}", color=GOLD)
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
        await log_action(interaction.guild, "UNTIMEOUT", str(member), color=GREEN)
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


@bot.tree.command(name="temizle_bot", description="Son mesajlar arasındaki bot mesajlarını temizler.")
@app_commands.checks.has_permissions(manage_messages=True)
@app_commands.guild_only()
async def temizle_bot(interaction, limit: app_commands.Range[int, 5, 100] = 50):
    await interaction.response.defer(ephemeral=True)
    try:
        deleted = await interaction.channel.purge(limit=limit, check=lambda m: m.author.bot)
        await interaction.followup.send(f"🤖 {len(deleted)} bot mesajı silindi.", ephemeral=True)
        await log_action(interaction.guild, "BOT PURGE", f"{interaction.user} {len(deleted)} bot mesajı sildi.")
    except discord.HTTPException:
        await interaction.followup.send("Bot mesajları temizlenemedi.", ephemeral=True)


@bot.tree.command(name="nuke", description="Bulunduğun kanalı siler ve aynı ayarlarla yeniden oluşturur.")
@app_commands.checks.has_permissions(manage_channels=True)
@app_commands.guild_only()
async def nuke(interaction):
    channel = interaction.channel
    pos = channel.position
    await respond(interaction, "💥 Kanal sıfırlanıyor...", ephemeral=True)
    try:
        new_channel = await channel.clone(reason=f"Nuke: {interaction.user}")
        await new_channel.edit(position=pos)
        await channel.delete(reason=f"Nuke: {interaction.user}")
        await new_channel.send(embed=make_embed("KANAL SIFIRLANDI", f"💥 Bu kanal {interaction.user.mention} tarafından sıfırlandı.", color=RED))
        await log_action(interaction.guild, "CHANNEL NUKE", f"{new_channel.name} sıfırlandı • Yetkili: {interaction.user}", color=RED)
    except discord.HTTPException:
        pass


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
    await log_action(interaction.guild, "CHANNEL LOCK", str(interaction.channel), color=GOLD)


@bot.tree.command(name="unlock", description="Kanalı açar.")
@app_commands.checks.has_permissions(manage_channels=True)
@app_commands.guild_only()
async def unlock(interaction):
    await interaction.channel.set_permissions(interaction.guild.default_role, send_messages=None)
    await respond(interaction, "🔓 Kanal açıldı.")
    await log_action(interaction.guild, "CHANNEL UNLOCK", str(interaction.channel), color=GREEN)


@bot.tree.command(
    name="kanalgizle",
    description="Belirtilen rolün tüm kanalları görmesini engeller."
)
@app_commands.describe(rol="Kanalları gizlemek istediğin rol")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.guild_only()
async def kanalgizle(interaction: discord.Interaction, rol: discord.Role):
    await interaction.response.defer(ephemeral=True)

    basarili = 0
    basarisiz = 0

    for kanal in interaction.guild.channels:
        try:
            await kanal.set_permissions(
                rol,
                view_channel=False,
                reason=f"{interaction.user} tarafından kanal gizleme"
            )
            basarili += 1
        except (discord.Forbidden, discord.HTTPException):
            basarisiz += 1

    await interaction.followup.send(
        f"🔒 **Kanal Gizleme Tamamlandı**\n\n"
        f"👤 Rol: {rol.mention}\n"
        f"✅ Başarılı: `{basarili}`\n"
        f"❌ Başarısız: `{basarisiz}`",
        ephemeral=True
    )


@bot.tree.command(
    name="kanalac",
    description="Belirtilen role tüm kanalları açar."
)
@app_commands.describe(rol="Kanalları açmak istediğin rol")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.guild_only()
async def kanalac(interaction: discord.Interaction, rol: discord.Role):
    await interaction.response.defer(ephemeral=True)

    basarili = 0
    basarisiz = 0

    for kanal in interaction.guild.channels:
        try:
            await kanal.set_permissions(
                rol,
                view_channel=True,
                reason=f"{interaction.user} tarafından kanal açma"
            )
            basarili += 1
        except (discord.Forbidden, discord.HTTPException):
            basarisiz += 1

    await interaction.followup.send(
        f"🔓 **Kanal Açma Tamamlandı**\n\n"
        f"👤 Rol: {rol.mention}\n"
        f"✅ Başarılı: `{basarili}`\n"
        f"❌ Başarısız: `{basarisiz}`",
        ephemeral=True
    )


# ================= ROLE MANAGEMENT =================

@bot.tree.command(name="rolver", description="Bir üyeye rol verir.")
@app_commands.checks.has_permissions(manage_roles=True)
@app_commands.guild_only()
async def rolver(
    interaction: discord.Interaction,
    member: discord.Member,
    role: discord.Role
):
    guild = interaction.guild

    if member.id == interaction.user.id:
        return await respond(interaction, "Kendine bu komutla rol veremezsin.", ephemeral=True)

    if role.is_default() or role.managed:
        return await respond(interaction, "Bu rol verilemez.", ephemeral=True)

    if role >= guild.me.top_role:
        return await respond(interaction, "Botun rolü hedef rolden yukarıda olmalı.", ephemeral=True)

    if role >= interaction.user.top_role and interaction.user.id != guild.owner_id:
        return await respond(interaction, "Bu rolden daha yüksek bir role sahip olmalısın.", ephemeral=True)

    try:
        await member.add_roles(role, reason=f"Rol veren: {interaction.user}")
        await respond(
            interaction,
            embed=make_embed(
                "ROL VERİLDİ",
                f"👤 **Üye:** {member.mention}\n"
                f"🎭 **Rol:** {role.mention}\n"
                f"🛡️ **Yetkili:** {interaction.user.mention}",
                color=GREEN
            )
        )
        await log_action(
            guild, "ROLE GIVEN",
            f"{member.mention} kullanıcısına {role.mention} rolü verildi."
        )
    except discord.HTTPException:
        await respond(interaction, "Rol verilemedi. Bot yetkilerini kontrol et.", ephemeral=True)


@bot.tree.command(name="rolal", description="Bir üyeden rol alır.")
@app_commands.checks.has_permissions(manage_roles=True)
@app_commands.guild_only()
async def rolal(
    interaction: discord.Interaction,
    member: discord.Member,
    role: discord.Role
):
    guild = interaction.guild

    if member.id == interaction.user.id:
        return await respond(interaction, "Kendinden bu komutla rol alamazsın.", ephemeral=True)

    if role.is_default() or role.managed:
        return await respond(interaction, "Bu rol alınamaz.", ephemeral=True)

    if role >= guild.me.top_role:
        return await respond(interaction, "Botun rolü hedef rolden yukarıda olmalı.", ephemeral=True)

    if role >= interaction.user.top_role and interaction.user.id != guild.owner_id:
        return await respond(interaction, "Bu rolden daha yüksek bir role sahip olmalısın.", ephemeral=True)

    if role not in member.roles:
        return await respond(interaction, "Bu üyede belirtilen rol bulunmuyor.", ephemeral=True)

    try:
        await member.remove_roles(role, reason=f"Rol alan: {interaction.user}")
        await respond(
            interaction,
            embed=make_embed(
                "ROL ALINDI",
                f"👤 **Üye:** {member.mention}\n"
                f"🎭 **Alınan rol:** {role.mention}\n"
                f"🛡️ **Yetkili:** {interaction.user.mention}",
                color=RED
            )
        )
        await log_action(
            guild, "ROLE REMOVED",
            f"{member.mention} kullanıcısından {role.mention} rolü alındı."
        )
    except discord.HTTPException:
        await respond(interaction, "Rol alınamadı. Bot yetkilerini kontrol et.", ephemeral=True)


@bot.tree.command(name="rolbilgi", description="Bir rol hakkında detaylı bilgi gösterir.")
@app_commands.guild_only()
async def rolbilgi(interaction: discord.Interaction, role: discord.Role):
    desc = (
        f"**Rol:** {role.mention}\n"
        f"**ID:** `{role.id}`\n"
        f"**Renk:** `{str(role.color)}`\n"
        f"**Üye Sayısı:** `{len(role.members)}`\n"
        f"**Sıra:** `{role.position}`\n"
        f"**Ayrı Gösteriliyor:** {'Evet' if role.hoist else 'Hayır'}\n"
        f"**Bahsedilebilir:** {'Evet' if role.mentionable else 'Hayır'}"
    )
    await respond(interaction, embed=make_embed("ROL BİLGİSİ", desc, color=role.color if role.color.value else PURPLE), ephemeral=True)


# ================= WARNINGS =================

@bot.tree.command(name="uyar", description="Üyeye uyarı verir.")
@app_commands.checks.has_permissions(moderate_members=True)
@app_commands.guild_only()
async def uyar(interaction, member: discord.Member, sebep: str):
    error = await hierarchy_error(interaction, member)
    if error:
        return await respond(interaction, error, ephemeral=True)
    conn = get_db()
    await conn.execute(
        "INSERT INTO warnings(guild_id,user_id,moderator_id,reason,created_at) VALUES(?,?,?,?,?)",
        (interaction.guild.id, member.id, interaction.user.id, sebep, utcnow().isoformat())
    )
    await conn.commit()
    async with conn.execute("SELECT COUNT(*) FROM warnings WHERE guild_id=? AND user_id=?", (interaction.guild.id, member.id)) as cursor:
        count = (await cursor.fetchone())[0]
    await respond(interaction, f"⚠️ {member.mention} uyarıldı. (Toplam uyarı: **{count}**)")
    await log_action(interaction.guild, "WARNING", f"{member} • {sebep}", color=GOLD)


@bot.tree.command(name="uyarilar", description="Üyenin son uyarılarını gösterir.")
@app_commands.checks.has_permissions(moderate_members=True)
@app_commands.guild_only()
async def uyarilar(interaction, member: discord.Member):
    conn = get_db()
    async with conn.execute(
        "SELECT id,reason,moderator_id FROM warnings WHERE guild_id=? AND user_id=? ORDER BY id DESC LIMIT 10",
        (interaction.guild.id, member.id)
    ) as cursor:
        rows = await cursor.fetchall()

    if not rows:
        return await respond(interaction, "Uyarı bulunamadı.", ephemeral=True)
    lines = [
        f"**#{r['id']}** {discord.utils.escape_markdown(r['reason'])} • <@{r['moderator_id']}>"
        for r in rows
    ]
    await respond(interaction, embed=make_embed("WARNINGS", "\n".join(lines)), ephemeral=True)


@bot.tree.command(name="uyarisil", description="Tek bir uyarıyı ID ile siler.")
@app_commands.checks.has_permissions(moderate_members=True)
@app_commands.guild_only()
async def uyarisil(interaction, uyari_id: int):
    conn = get_db()
    cur = await conn.execute(
        "DELETE FROM warnings WHERE id=? AND guild_id=?",
        (uyari_id, interaction.guild.id)
    )
    await conn.commit()
    await respond(interaction, "🗑️ Uyarı silindi." if cur.rowcount else "Uyarı bulunamadı.", ephemeral=True)


@bot.tree.command(name="uyaritemizle", description="Üyenin tüm uyarılarını sıfırlar.")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.guild_only()
async def uyaritemizle(interaction, member: discord.Member):
    conn = get_db()
    cur = await conn.execute(
        "DELETE FROM warnings WHERE guild_id=? AND user_id=?",
        (interaction.guild.id, member.id)
    )
    await conn.commit()
    await respond(interaction, f"🧹 {member.mention} adlı üyenin **{cur.rowcount}** uyarısı temizlendi.", ephemeral=True)


# ================= SERVER TOOLS =================

@bot.tree.command(name="logkanal", description="Log kanalını ayarlar.")
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.guild_only()
async def logkanal(interaction, channel: discord.TextChannel):
    conn = get_db()
    await conn.execute("""
        INSERT INTO settings(guild_id,log_channel_id) VALUES(?,?)
        ON CONFLICT(guild_id) DO UPDATE SET log_channel_id=excluded.log_channel_id
    """, (interaction.guild.id, channel.id))
    await conn.commit()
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
    joined = discord.utils.format_dt(m.joined_at, 'R') if isinstance(m, discord.Member) and m.joined_at else "Bilinmiyor"
    desc = (
        f"**Kullanıcı:** {m}\n**ID:** `{m.id}`\n**Bot:** {'Evet' if m.bot else 'Hayır'}\n"
        f"**Hesap Oluşturma:** {discord.utils.format_dt(m.created_at, 'F')}\n"
        f"**Sunucuya Katılım:** {joined}"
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


@bot.tree.command(name="yardim", description="Tüm komut kategorilerini gösterir.")
async def yardim(interaction):
    categories = {
        "🛡️ Koruma & Guard": "`/guard`, `/guardekle`, `/guardcikar`, `/antispam`, `/antilink`, `/rolal`, `/rolver`, `/rolbilgi`",
        "🔨 Moderasyon": "`/ban`, `/unban`, `/kick`, `/timeout`, `/untimeout`, `/purge`, `/temizle_bot`, `/nuke`, `/uyar`, `/uyarilar`, `/uyarisil`, `/uyaritemizle`",
        "💰 Ekonomi": "`/bakiye`, `/gunluk`, `/calis`, `/soygun`, `/gonder`, `/zenginler`, `/ekonomiduzenle`",
        "📈 Seviye": "`/seviye`, `/siralama`",
        "🎫 Destek & Rol Paneli": "`/ticketpanel`, `/rolpanel`",
        "⚙️ Sunucu": "`/logkanal`, `/duyuru`, `/hosgeldin`, `/otorol`, `/lock`, `/unlock`, `/slowmode`, `/kanalgizle`, `/kanalac`",
        "🎉 Eğlence & Çekiliş": "`/cekilis`, `/anket`, `/zar`, `/yazitura`, `/rastgele`, `/8ball`",
        "📊 Bilgi & Araçlar": "`/ping`, `/botinfo`, `/sunucu`, `/kullanici`, `/avatar`, `/istatistik`, `/hatirlat`"
    }
    e = make_embed(f"KRYZETH KOMUT MERKEZİ • V{VERSION}", "\n\n".join(f"**{k}**\n{v}" for k, v in categories.items()))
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
    conn = get_db()
    async with conn.execute("SELECT COUNT(*) FROM warnings") as c1:
        w_count = (await c1.fetchone())[0]
    async with conn.execute("SELECT COUNT(*) FROM reminders") as c2:
        r_count = (await c2.fetchone())[0]
    async with conn.execute("SELECT COUNT(*) FROM tickets") as c3:
        t_count = (await c3.fetchone())[0]
    async with conn.execute("SELECT COUNT(*) FROM economy") as c4:
        e_count = (await c4.fetchone())[0]

    desc = (
        f"**Sunucular:** {len(bot.guilds)}\n"
        f"**Slash komutları:** {len(bot.tree.get_commands())}\n"
        f"**Uyarılar:** {w_count}\n"
        f"**Hatırlatmalar:** {r_count}\n"
        f"**Açık ticket:** {t_count}\n"
        f"**Kayıtlı ekonomi hesabı:** {e_count}"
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
    except Exception:
        logger.exception("Bot çalıştırılırken kritik hata oluştu.")

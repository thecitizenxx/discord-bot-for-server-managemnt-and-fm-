import discord
from discord.ext import commands
import psycopg2
import pylast
import os
import time
import random
from datetime import timedelta

# ================= CONFIG =================

DISCORD_TOKEN = os.environ["DISCORD_TOKEN"]
DATABASE_URL = os.environ["DATABASE_URL"]

LASTFM_API_KEY = os.environ["LASTFM_API_KEY"]
LASTFM_API_SECRET = os.environ["LASTFM_API_SECRET"]

# ==========================================

intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix=".", intents=intents)

network = pylast.LastFMNetwork(
    api_key=LASTFM_API_KEY,
    api_secret=LASTFM_API_SECRET,
)

# ================= DATABASE =================

conn = psycopg2.connect(DATABASE_URL)
cursor = conn.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    lastfm TEXT
)
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS levels (
    user_id TEXT PRIMARY KEY,
    xp INT,
    level INT
)
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS warns (
    user_id TEXT,
    reason TEXT
)
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS afk (
    user_id TEXT PRIMARY KEY,
    reason TEXT
)
""")

conn.commit()

# ================= GLOBAL COOLDOWN =================

cooldown_enabled = True
np_locked = False
np_message_count = 0

# ================= EVENTS =================

@bot.event
async def on_ready():
    print(f"🔥 Logged in as {bot.user}")

@bot.event
async def on_message(message):
    global np_locked, np_message_count

    if message.author.bot:
        return

    uid = str(message.author.id)

    # ---------- LEVEL SYSTEM ----------

    cursor.execute("SELECT xp, level FROM levels WHERE user_id=%s", (uid,))
    data = cursor.fetchone()

    if data:
        xp, level = data
        xp += random.randint(5, 12)

        if xp >= level * 100:
            level += 1
            xp = 0
            await message.channel.send(f"🎉 {message.author.mention} leveled up to **{level}**!")

        cursor.execute(
            "UPDATE levels SET xp=%s, level=%s WHERE user_id=%s",
            (xp, level, uid)
        )
    else:
        cursor.execute("INSERT INTO levels VALUES (%s,%s,%s)", (uid, 5, 1))

    conn.commit()

    # ---------- AFK REMOVE ----------

    cursor.execute("SELECT reason FROM afk WHERE user_id=%s", (uid,))
    if cursor.fetchone():
        cursor.execute("DELETE FROM afk WHERE user_id=%s", (uid,))
        conn.commit()
        await message.channel.send("👋 Welcome back! AFK removed.")

    # ---------- AFK MENTION ----------

    for member in message.mentions:
        cursor.execute("SELECT reason FROM afk WHERE user_id=%s", (str(member.id),))
        result = cursor.fetchone()
        if result:
            await message.channel.send(
                f"😴 **{member.name} is AFK**\nReason: {result[0]}"
            )

    # ---------- GLOBAL FM COOLDOWN ----------

    if np_locked:
        np_message_count += 1
        if np_message_count >= 10:
            np_locked = False
            np_message_count = 0

    await bot.process_commands(message)

# ================= LASTFM =================

@bot.command()
async def login(ctx, username):
    cursor.execute(
        "INSERT INTO users VALUES (%s,%s) ON CONFLICT (user_id) DO UPDATE SET lastfm=%s",
        (str(ctx.author.id), username, username)
    )
    conn.commit()
    await ctx.send("✅ Last.fm linked.")

@bot.command()
async def logout(ctx):
    cursor.execute("DELETE FROM users WHERE user_id=%s", (str(ctx.author.id),))
    conn.commit()
    await ctx.send("👋 Last.fm unlinked.")

@bot.command()
async def np(ctx):
    global np_locked, np_message_count

    if cooldown_enabled and np_locked:
        msg = await ctx.send("⏳ FM cooldown active (10 messages required).")
        await msg.delete(delay=3)
        await ctx.message.delete()
        return

    cursor.execute("SELECT lastfm FROM users WHERE user_id=%s", (str(ctx.author.id),))
    data = cursor.fetchone()

    if not data:
        return await ctx.send("Use `.login username`")

    user = network.get_user(data[0])
    track = user.get_now_playing()
    status = "🎧 Now Playing"

    if not track:
        recent = user.get_recent_tracks(limit=1)
        if not recent:
            return await ctx.send("No tracks found.")
        track = recent[0].track
        ts = recent[0].timestamp
        mins = (int(time.time()) - int(ts)) // 60
        status = f"🕒 Last played {mins} min ago"

    artist = track.artist.name
    title = track.title

    try:
        album = track.get_album()
        album_name = album.get_name() if album else "Unknown"
    except:
        album_name = "Unknown"

    try:
        cover = track.get_cover_image()
    except:
        cover = ""

    embed = discord.Embed(
        title=title,
        description=f"{status}\n**Artist:** {artist}\n**Album:** {album_name}",
        color=0x1db954
    )

    if cover:
        embed.set_thumbnail(url=cover)

    msg = await ctx.send(embed=embed)
    await msg.add_reaction("🔥")
    await msg.add_reaction("🗑️")

    if cooldown_enabled:
        np_locked = True
        np_message_count = 0

# ================= MODERATION =================

@bot.command()
@commands.has_permissions(manage_messages=True)
async def warn(ctx, member: discord.Member, *, reason="No reason provided"):
    cursor.execute("INSERT INTO warns VALUES (%s,%s)", (str(member.id), reason))
    conn.commit()

    try:
        await member.send(f"⚠️ Warned in {ctx.guild.name}\nReason: {reason}")
    except:
        pass

    await ctx.send(f"⚠️ {member.mention} warned.")

@bot.command()
@commands.has_permissions(moderate_members=True)
async def mute(ctx, member: discord.Member, *, reason="No reason provided"):
    until = discord.utils.utcnow() + timedelta(hours=1)
    await member.timeout(until, reason=reason)

    try:
        await member.send(f"🔇 Muted in {ctx.guild.name}\nReason: {reason}")
    except:
        pass

    await ctx.send(f"🔇 {member.mention} muted for 1 hour.")
@bot.command()
@commands.has_permissions(moderate_members=True)
async def unmute(ctx, member: discord.Member):
    try:
        await member.timeout(None)

        try:
            await member.send(f"🔊 You were unmuted in {ctx.guild.name}")
        except:
            pass

        await ctx.send(f"🔊 {member.mention} unmuted.")

    except discord.Forbidden:
        await ctx.send("❌ I don't have permission to unmute this user.")


@bot.command()
@commands.has_permissions(ban_members=True)
async def ban(ctx, member: discord.Member, *, reason="No reason provided"):
    try:
        await member.send(f"🔨 Banned from {ctx.guild.name}\nReason: {reason}")
    except:
        pass

    await ctx.guild.ban(member, reason=reason)
    await ctx.send(f"🔨 {member.mention} banned.")
@bot.command()
@commands.has_permissions(ban_members=True)
async def unban(ctx, user_id: int):
    try:
        user = await bot.fetch_user(user_id)
        await ctx.guild.unban(user)

        try:
            await user.send(f"🔓 You were unbanned from {ctx.guild.name}")
        except:
            pass

        await ctx.send(f"🔓 Unbanned {user}")

    except discord.NotFound:
        await ctx.send("❌ User not found.")
    except discord.Forbidden:
        await ctx.send("❌ I don't have permission to unban.")


# ================= LEVEL CHECK =================

@bot.command()
async def level(ctx, member: discord.Member=None):
    member = member or ctx.author
    cursor.execute("SELECT xp, level FROM levels WHERE user_id=%s", (str(member.id),))
    data = cursor.fetchone()

    if not data:
        return await ctx.send("No level data.")

    await ctx.send(f"📊 **{member.name}**\nLevel: {data[1]}\nXP: {data[0]}")

# ================= AFK =================

@bot.command()
async def afk(ctx, *, reason="AFK"):
    cursor.execute(
        "INSERT INTO afk VALUES (%s,%s) ON CONFLICT (user_id) DO UPDATE SET reason=%s",
        (str(ctx.author.id), reason, reason)
    )
    conn.commit()

    await ctx.send(f"😴 {ctx.author.name} is now AFK: {reason}")

# ================= COOLDOWN TOGGLE =================

@bot.command()
@commands.has_permissions(manage_messages=True)
async def npcooldown(ctx, mode):
    global cooldown_enabled, np_locked, np_message_count

    if mode.lower() == "on":
        cooldown_enabled = True
        np_locked = False
        np_message_count = 0
        await ctx.send("🛡 Cooldown ON")

    elif mode.lower() == "off":
        cooldown_enabled = False
        np_locked = False
        np_message_count = 0
        await ctx.send("🚫 Cooldown OFF")

# ================= RUN =================

bot.run(DISCORD_TOKEN)

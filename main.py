import asyncio
import aiohttp
import json
import os
import time
from collections import defaultdict

from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
)

# =========================================================
# CONFIG
# =========================================================

BOT_TOKEN = "8560010324:AAGK_JxgvYHwUxwgYcEonkBhDGCAFWzQacs"

OPENSEA_KEYS = [
    "0d93e34216ca44",
    "f7f62ee1e9224d",
    "YOUR_OPENSEA_KEY_3"
]

CHECK_INTERVAL = 30

USERS_FILE = "users.json"
CACHE_FILE = "seen_events.json"

# =========================================================
# GLOBALS
# =========================================================

current_key_index = 0

recent_activities = defaultdict(list)

eth_price_cache = {
    "price": 0,
    "updated": 0
}

# =========================================================
# FILE SETUP
# =========================================================

if not os.path.exists(USERS_FILE):
    with open(USERS_FILE, "w") as f:
        json.dump({}, f)

if not os.path.exists(CACHE_FILE):
    with open(CACHE_FILE, "w") as f:
        json.dump([], f)

# USERS
try:

    with open(USERS_FILE, "r") as f:
        users = json.load(f)

    if not isinstance(users, dict):
        users = {}

except:
    users = {}

# EVENTS
try:

    with open(CACHE_FILE, "r") as f:
        loaded = json.load(f)

    if isinstance(loaded, list):
        seen_events = set(loaded)
    else:
        seen_events = set()

except:
    seen_events = set()

# =========================================================
# SAVE
# =========================================================

def save_users():

    with open(USERS_FILE, "w") as f:
        json.dump(users, f, indent=2)

def save_seen():

    with open(CACHE_FILE, "w") as f:
        json.dump(list(seen_events), f)

# =========================================================
# HELPERS
# =========================================================

def short(addr):

    if not addr:
        return "Unknown"

    return f"{addr[:6]}...{addr[-4:]}"

def ensure_user(chat_id):

    chat_id = str(chat_id)

    if chat_id not in users:

        users[chat_id] = {
            "wallets": {}
        }

        save_users()

def get_headers():

    global current_key_index

    key = OPENSEA_KEYS[current_key_index]

    current_key_index = (
        current_key_index + 1
    ) % len(OPENSEA_KEYS)

    return {
        "accept": "application/json",
        "x-api-key": key
    }

# =========================================================
# ETH PRICE
# =========================================================

async def get_eth_price():

    if time.time() - eth_price_cache["updated"] < 30:
        return eth_price_cache["price"]

    urls = [
        "https://api.coingecko.com/api/v3/simple/price?ids=ethereum&vs_currencies=usd",
        "https://api.binance.com/api/v3/ticker/price?symbol=ETHUSDT",
        "https://api.coinbase.com/v2/prices/ETH-USD/spot",
        "https://api.kraken.com/0/public/Ticker?pair=ETHUSD"
    ]

    async with aiohttp.ClientSession() as session:

        for url in urls:

            try:

                async with session.get(
                    url,
                    timeout=10
                ) as r:

                    data = await r.json()

                    if "coingecko" in url:

                        price = float(
                            data["ethereum"]["usd"]
                        )

                    elif "binance" in url:

                        price = float(
                            data["price"]
                        )

                    elif "coinbase" in url:

                        price = float(
                            data["data"]["amount"]
                        )

                    else:

                        price = float(
                            data["result"]["XETHZUSD"]["c"][0]
                        )

                    eth_price_cache["price"] = price
                    eth_price_cache["updated"] = time.time()

                    return price

            except:
                continue

    return 0

# =========================================================
# FETCH EVENTS
# =========================================================

async def fetch_events(wallet):

    url = (
        f"https://api.opensea.io/api/v2/events/accounts/"
        f"{wallet}?limit=20"
    )

    async with aiohttp.ClientSession() as session:

        try:

            async with session.get(
                url,
                headers=get_headers(),
                timeout=20
            ) as r:

                if r.status == 429:
                    print("RATE LIMITED")

                if r.status != 200:
                    return []

                data = await r.json()

                # DEBUG
                print(json.dumps(data, indent=2))

                return (
                    data.get("asset_events")
                    or data.get("events")
                    or []
                )

        except Exception as e:

            print("FETCH ERROR:", e)

            return []

# =========================================================
# BUILD MESSAGE
# =========================================================

async def build_message(
    event,
    username,
    wallet_address
):

    nft = event.get("nft", {})

    collection = nft.get(
        "collection",
        "Unknown"
    )

    identifier = nft.get(
        "identifier",
        "Unknown"
    )

    nft_link = nft.get(
        "permalink",
        "N/A"
    )

    collection_slug = (
        collection.lower()
        .replace(" ", "-")
    )

    project_link = (
        f"https://opensea.io/collection/"
        f"{collection_slug}"
    )

    tx_hash = event.get(
        "transaction",
        ""
    )

    tx_link = (
        f"https://etherscan.io/tx/{tx_hash}"
        if tx_hash else "N/A"
    )

    seller_addr = str(
        event.get("seller", "")
    ).lower()

    buyer_addr = str(
        event.get("buyer", "")
    ).lower()

    seller = short(seller_addr)
    buyer = short(buyer_addr)

    payment = event.get("payment", {})

    quantity = payment.get(
        "quantity",
        "0"
    )

    try:
        eth_amount = float(quantity) / 1e18
    except:
        eth_amount = 0

    eth_price = await get_eth_price()

    usd = eth_amount * eth_price

    wallet_address = wallet_address.lower()

    event_type = str(
        event.get("event_type", "")
    ).lower()

    print("EVENT TYPE:", event_type)

    # =====================================================
    # ACTION DETECT
    # =====================================================

    if wallet_address == seller_addr:

        action = "SELL"

    elif wallet_address == buyer_addr:

        action = "BUY"

    else:

        if any(x in event_type for x in [
            "cancel",
            "cancelled"
        ]):

            action = "CANCEL"

        elif any(x in event_type for x in [
            "list",
            "listed",
            "created",
            "item_listed"
        ]):

            action = "LIST"

        else:

            action = "ACTIVITY"

    # =====================================================
    # SELL
    # =====================================================

    if action == "SELL":

        msg = (
            f"🔴 SELL\n\n"
            f"👤 User: {username}\n\n"
            f"🖼 NFT:\n"
            f"{collection} #{identifier}\n\n"
            f"💰 Price:\n"
            f"{eth_amount:.4f} ETH "
            f"(${usd:,.0f})\n\n"
            f"🛒 Sold To:\n"
            f"{buyer}\n\n"
            f"🏪 Marketplace:\n"
            f"OpenSea\n\n"
            f"🔗 Project:\n"
            f"{project_link}\n\n"
            f"🖼 NFT Link:\n"
            f"{nft_link}\n\n"
            f"📦 TX Hash:\n"
            f"{tx_hash}\n\n"
            f"🌐 TX:\n"
            f"{tx_link}"
        )

    # =====================================================
    # BUY
    # =====================================================

    elif action == "BUY":

        msg = (
            f"🟢 BUY\n\n"
            f"👤 User: {username}\n\n"
            f"🖼 NFT:\n"
            f"{collection} #{identifier}\n\n"
            f"💰 Price:\n"
            f"{eth_amount:.4f} ETH "
            f"(${usd:,.0f})\n\n"
            f"🏷 Bought From:\n"
            f"{seller}\n\n"
            f"🏪 Marketplace:\n"
            f"OpenSea\n\n"
            f"🔗 Project:\n"
            f"{project_link}\n\n"
            f"🖼 NFT Link:\n"
            f"{nft_link}\n\n"
            f"📦 TX Hash:\n"
            f"{tx_hash}\n\n"
            f"🌐 TX:\n"
            f"{tx_link}"
        )

    # =====================================================
    # LIST
    # =====================================================

    elif action == "LIST":

        msg = (
            f"📌 NEW LISTING\n\n"
            f"👤 User: {username}\n\n"
            f"🖼 NFT:\n"
            f"{collection} #{identifier}\n\n"
            f"💰 List Price:\n"
            f"{eth_amount:.4f} ETH "
            f"(${usd:,.0f})\n\n"
            f"🔗 Project:\n"
            f"{project_link}\n\n"
            f"🖼 NFT Link:\n"
            f"{nft_link}"
        )

    # =====================================================
    # CANCEL
    # =====================================================

    elif action == "CANCEL":

        msg = (
            f"❌ LISTING CANCELED\n\n"
            f"👤 User: {username}\n\n"
            f"🖼 NFT:\n"
            f"{collection} #{identifier}\n\n"
            f"🔗 Project:\n"
            f"{project_link}"
        )

    # =====================================================
    # OTHER
    # =====================================================

    else:

        msg = (
            f"⚡ ACTIVITY\n\n"
            f"👤 User: {username}\n\n"
            f"🖼 NFT:\n"
            f"{collection} #{identifier}\n\n"
            f"📌 Event Type:\n"
            f"{event_type}"
        )

    return msg

# =========================================================
# TRACKER LOOP
# =========================================================

async def tracker(app):

    while True:

        try:

            unique_wallets = {}

            # BUILD UNIQUE WALLET LIST

            for chat_id, user_data in users.items():

                wallets = user_data.get(
                    "wallets",
                    {}
                )

                for username, info in wallets.items():

                    if info.get("paused"):
                        continue

                    wallet = info["address"].lower()

                    if wallet not in unique_wallets:

                        unique_wallets[wallet] = []

                    unique_wallets[wallet].append({
                        "chat_id": chat_id,
                        "username": username
                    })

            # FETCH ONCE

            for wallet, subscribers in unique_wallets.items():

                events = await fetch_events(wallet)

                await asyncio.sleep(0.5)

                for event in events:

                    tx_hash = str(
                        event.get(
                            "transaction",
                            ""
                        )
                    )

                    event_type = str(
                        event.get(
                            "event_type",
                            ""
                        )
                    )

                    nft = event.get("nft", {})

                    identifier = str(
                        nft.get(
                            "identifier",
                            ""
                        )
                    )

                    event_id = (
                        tx_hash +
                        event_type +
                        identifier
                    )

                    if event_id in seen_events:
                        continue

                    seen_events.add(event_id)

                    if len(seen_events) > 5000:
                        seen_events.clear()

                    save_seen()

                    # SEND TO SUBSCRIBERS

                    for sub in subscribers:

                        chat_id = sub["chat_id"]
                        username = sub["username"]

                        msg = await build_message(
                            event,
                            username,
                            wallet
                        )

                        key = (
                            f"{chat_id}_{username}"
                        )

                        recent_activities[
                            key
                        ].append(msg)

                        if len(
                            recent_activities[key]
                        ) > 5:

                            recent_activities[
                                key
                            ].pop(0)

                        try:

                            await app.bot.send_message(
                                chat_id=int(chat_id),
                                text=msg
                            )

                        except Exception as e:

                            print(
                                "SEND ERROR:",
                                e
                            )

            await asyncio.sleep(CHECK_INTERVAL)

        except Exception as e:

            print(
                "TRACKER ERROR:",
                e
            )

            await asyncio.sleep(5)

# =========================================================
# COMMANDS
# =========================================================

async def add_wallet(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    try:

        chat_id = str(
            update.effective_chat.id
        )

        ensure_user(chat_id)

        username = context.args[0]
        address = context.args[1]

        address = address.lower()

        # DUPLICATE CHECK

        for existing_name, info in users[
            chat_id
        ]["wallets"].items():

            existing_address = (
                info["address"].lower()
            )

            if existing_address == address:

                await update.message.reply_text(
                    f"⚠️ Wallet already subscribed.\n\n"
                    f"Existing Name:\n"
                    f"{existing_name}"
                )

                return

            if existing_name.lower() == username.lower():

                await update.message.reply_text(
                    f"⚠️ Name already exists.\n\n"
                    f"Use another name."
                )

                return

        # SAVE

        users[chat_id]["wallets"][username] = {
            "address": address,
            "paused": False
        }

        save_users()

        await update.message.reply_text(
            f"✅ Wallet Added\n\n"
            f"👤 Name: {username}\n"
            f"📦 Address:\n{address}"
        )

    except:

        await update.message.reply_text(
            "Usage:\n"
            "/add username wallet"
        )

async def remove_wallet(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    try:

        chat_id = str(
            update.effective_chat.id
        )

        username = context.args[0]

        if username in users[chat_id]["wallets"]:

            del users[chat_id]["wallets"][username]

            save_users()

            await update.message.reply_text(
                f"🗑 Removed {username}"
            )

        else:

            await update.message.reply_text(
                "Wallet not found."
            )

    except:

        await update.message.reply_text(
            "Usage:\n"
            "/remove username"
        )

async def list_wallets(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = str(
        update.effective_chat.id
    )

    ensure_user(chat_id)

    wallets = users[chat_id]["wallets"]

    if not wallets:

        await update.message.reply_text(
            "No wallets tracked."
        )

        return

    text = "📋 TRACKED WALLETS\n\n"

    for username, info in wallets.items():

        status = (
            "⏸"
            if info.get("paused")
            else "🟢"
        )

        text += f"{status} {username}\n"

    await update.message.reply_text(text)

async def pause_wallet(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    try:

        chat_id = str(
            update.effective_chat.id
        )

        username = context.args[0]

        users[chat_id]["wallets"][username][
            "paused"
        ] = True

        save_users()

        await update.message.reply_text(
            f"⏸ Paused {username}"
        )

    except:

        await update.message.reply_text(
            "Usage:\n"
            "/pause username"
        )

async def resume_wallet(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    try:

        chat_id = str(
            update.effective_chat.id
        )

        username = context.args[0]

        users[chat_id]["wallets"][username][
            "paused"
        ] = False

        save_users()

        await update.message.reply_text(
            f"▶️ Resumed {username}"
        )

    except:

        await update.message.reply_text(
            "Usage:\n"
            "/resume username"
        )

async def recent(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    try:

        chat_id = str(
            update.effective_chat.id
        )

        username = context.args[0]

        key = f"{chat_id}_{username}"

        acts = recent_activities.get(
            key,
            []
        )

        if not acts:

            await update.message.reply_text(
                "No recent activity."
            )

            return

        text = "\n\n━━━━━━━━━━━━━━\n\n".join(
            acts[-5:]
        )

        await update.message.reply_text(
            text[:4000]
        )

    except:

        await update.message.reply_text(
            "Usage:\n"
            "/recent username"
        )

async def help_cmd(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    text = (
        "📚 COMMANDS\n\n"
        "/add <name> <wallet>\n"
        "/remove <name>\n"
        "/list\n"
        "/pause <name>\n"
        "/resume <name>\n"
        "/recent <name>\n"
        "/help"
    )

    await update.message.reply_text(text)

async def start_cmd(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    text = (
        "👋 Welcome to OpenSea Wallet Tracker Bot\n\n"

        "Track NFT wallet activity:\n"
        "• Buy\n"
        "• Sell\n"
        "• Listings\n"
        "• Listing Cancel\n\n"

        "📚 Commands:\n\n"
        "/add <name> <wallet>\n"
        "/remove <name>\n"
        "/list\n"
        "/pause <name>\n"
        "/resume <name>\n"
        "/recent <name>\n"
        "/help"
    )

    await update.message.reply_text(text)

# =========================================================
# STARTUP
# =========================================================

async def on_start(app):

    asyncio.create_task(
        tracker(app)
    )

# =========================================================
# MAIN
# =========================================================

def main():

    app = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .post_init(on_start)
        .build()
    )

    app.add_handler(
        CommandHandler("add", add_wallet)
    )

    app.add_handler(
        CommandHandler("remove", remove_wallet)
    )

    app.add_handler(
        CommandHandler("list", list_wallets)
    )

    app.add_handler(
        CommandHandler("pause", pause_wallet)
    )

    app.add_handler(
        CommandHandler("resume", resume_wallet)
    )

    app.add_handler(
        CommandHandler("recent", recent)
    )

    app.add_handler(
        CommandHandler("start", start_cmd)
    )

    app.add_handler(
        CommandHandler("help", help_cmd)
    )

    print("BOT RUNNING...")

    app.run_polling()

if __name__ == "__main__":
    main()

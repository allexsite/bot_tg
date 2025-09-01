import asyncio
import random
import re
import html
import os
from datetime import datetime
import httpx
import aiosqlite
from aiogram import Bot, Dispatcher, types, Router
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import ReplyKeyboardBuilder, InlineKeyboardBuilder
from apscheduler.schedulers.asyncio import AsyncIOScheduler

# ------------------ Настройки ------------------
API_TOKEN = "8330880478:AAHX9vBwz9e5eNd-Jm9b4WBEuxgsbXy83gc"
OPENROUTER_API_KEY = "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"
MODEL = "deepseek/deepseek-r1"
OWNER_ID = 1500405413

bot = Bot(token=API_TOKEN)
dp = Dispatcher()
router = Router()
dp.include_router(router)

# ------------------ Пути к базам ------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DB = os.path.join(BASE_DIR, "ideas_cache.db")
ARCHIVE_DB = os.path.join(BASE_DIR, "ideas_archive.db")

# ------------------ Категории ------------------
CATEGORIES = {
    "Мотивация": "🔥",
    "Креатив": "🎨",
    "Здоровье": "💚",
    "Личностный рост": "🌱",
    "Финансы": "💰"
}
EMOJI_LIST = ["💡", "✨", "🚀", "🎯", "🌟", "💎"]

# ------------------ Пользовательские состояния ------------------
user_last_category = {}
user_last_idea = {}
auto_subscribers = set()

# ------------------ Логирование ------------------
async def log_action(user, action: str, idea: str = None):
    user_name = getattr(user.from_user, 'full_name', 'Unknown')
    user_id = getattr(user.from_user, 'id', 0)
    time_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_text = f"[{time_str}] User: {user_name} ({user_id}) Action: {action}"
    if idea:
        log_text += f"\nIdea:\n{idea}\n{'-'*60}"
    print(log_text)

# ------------------ Инициализация баз ------------------
async def init_databases():
    # Кэш
    async with aiosqlite.connect(CACHE_DB) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS ideas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT,
                content TEXT UNIQUE
            )
        """)
        await db.commit()
        # Проверяем таблицы
        cursor = await db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row[0] for row in await cursor.fetchall()]
        print(f"✅ {CACHE_DB} готова. Таблицы: {tables}")

    # Архив
    async with aiosqlite.connect(ARCHIVE_DB) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS archive (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT,
                content TEXT UNIQUE
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS user_seen (
                user_id INTEGER,
                category TEXT,
                content TEXT,
                UNIQUE(user_id, content)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS user_saved (
                user_id INTEGER,
                content TEXT,
                UNIQUE(user_id, content)
            )
        """)
        await db.commit()
        cursor = await db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row[0] for row in await cursor.fetchall()]
        print(f"✅ {ARCHIVE_DB} готова. Таблицы: {tables}")

# ------------------ Форматирование и генерация идей ------------------
def process_content(content: str) -> str:
    return content.replace('<think>', '').replace('</think>', '').strip()

def generate_advice(description: str, category: str) -> str:
    verbs = ["используйте", "примените", "попробуйте", "развивайте", "внедрите"]
    verb = random.choice(verbs)
    short_desc = description if len(description) < 100 else description[:100] + "…"
    return f"{verb.capitalize()} эту идею, чтобы улучшить {category.lower()}: {short_desc}"

def format_idea_as_article(category: str, idea_text: str) -> str:
    text = re.sub(r'[*"]', '', idea_text).strip()
    title_match = re.search(r'название[:\-]?\s*(.+)', text, re.IGNORECASE)
    desc_match = re.search(r'описание[:\-]?\s*(.+)', text, re.IGNORECASE)
    title = title_match.group(1).strip() if title_match else None
    description = desc_match.group(1).strip() if desc_match else None
    if not title or not description:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not title and lines:
            title = lines[0]
        if not description and len(lines) > 1:
            description = " ".join(lines[1:])
    if not title:
        title = f"Идея по теме {category}"
    if not description:
        description = f"Короткая идея для категории {category}. {random.choice(EMOJI_LIST)}"
    words = description.split()
    description = " ".join(words[:500])
    title = html.escape(title)
    description = html.escape(description)
    advice = generate_advice(description, category)
    article = (
        f"📰 <b>{title}</b>\n\n"
        f"✏️ <i>{description}</i>\n\n"
        f"📌 <b>Категория:</b> {CATEGORIES.get(category,'💡')} {category}\n"
        f"💡 <b>Совет:</b> {advice}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    )
    return article

# ------------------ Генерация идеи через API ------------------
async def save_to_archive(category: str, content: str):
    async with aiosqlite.connect(ARCHIVE_DB) as db:
        await db.execute("INSERT OR IGNORE INTO archive (category, content) VALUES (?,?)", (category, content))
        await db.commit()

async def generate_idea(category: str) -> str:
    prompt = f"Сгенерируй короткую и понятную идею по теме '{category}'. Формат: название на первой строке, описание на второй. Не длиннее 500 слов."
    headers = {"Authorization": f"Bearer {OPENROUTER_API_KEY}", "Content-Type": "application/json"}
    data = {"model": MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 600}
    try:
        async with httpx.AsyncClient(timeout=40) as client:
            response = await client.post("https://openrouter.ai/api/v1/chat/completions", headers=headers, json=data)
        response.raise_for_status()
        content = process_content(response.json()["choices"][0]["message"]["content"])
        if not content or len(content.split()) < 5:
            raise ValueError("Слишком короткий ответ API")
        async with aiosqlite.connect(CACHE_DB) as db:
            await db.execute("INSERT OR REPLACE INTO ideas (category, content) VALUES (?,?)", (category, content))
            await db.commit()
        await save_to_archive(category, content)
        return content
    except Exception as e:
        print(f"❌ Ошибка генерации идеи: {e}")
        async with aiosqlite.connect(ARCHIVE_DB) as db:
            cursor = await db.execute("SELECT content FROM archive WHERE category = ? ORDER BY RANDOM() LIMIT 1", (category,))
            row = await cursor.fetchone()
            return row[0] if row else "Видимо из-за технических шоколадок не думается. Попробуйте позже..."

async def mark_idea_seen(user_id: int, category: str, content: str):
    async with aiosqlite.connect(ARCHIVE_DB) as db:
        await db.execute("INSERT OR IGNORE INTO user_seen (user_id, category, content) VALUES (?, ?, ?)", (user_id, category, content))
        await db.commit()

async def save_user_idea(user_id: int, idea: str):
    async with aiosqlite.connect(ARCHIVE_DB) as db:
        await db.execute("INSERT OR IGNORE INTO user_saved (user_id, content) VALUES (?,?)", (user_id, idea))
        await db.commit()

async def get_idea_for_user(user_id: int, category: str, user_obj=None) -> str:
    content = await generate_idea(category)
    async with aiosqlite.connect(ARCHIVE_DB) as db:
        cursor = await db.execute("""
            SELECT content FROM archive
            WHERE category = ? AND content NOT IN (
                SELECT content FROM user_seen WHERE user_id = ? AND category = ?
            )
            ORDER BY RANDOM() LIMIT 1
        """, (category, user_id, category))
        row = await cursor.fetchone()
        idea = row[0] if row else content
        await mark_idea_seen(user_id, category, idea)
        await save_to_archive(category, idea)
    formatted_idea = format_idea_as_article(category, idea)
    user_last_idea[user_id] = formatted_idea
    if user_obj:
        await log_action(user_obj, f"Получил идею по категории '{category}'", formatted_idea)
    return formatted_idea

# ------------------ Отправка с имитацией набора ------------------
async def type_and_replace(chat_id: int, idea_text_func, user_obj=None, reply_markup=None):
    try:
        await bot.send_chat_action(chat_id, action="typing")
        await asyncio.sleep(1.5)
        idea_text = await idea_text_func()
        await bot.send_message(chat_id, idea_text, parse_mode="HTML", reply_markup=reply_markup)
    except Exception as e:
        print(f"Ошибка type_and_replace: {e}")

# ------------------ Клавиатуры ------------------
def main_menu_keyboard(user_id=None):
    kb = ReplyKeyboardBuilder()
    kb.button(text="💡 Получить идею")
    kb.button(text="📥 Авторассылка")
    kb.button(text="📂 Сохранённые идеи")
    if user_id == OWNER_ID:
        kb.button(text="🗑 Очистить кеш и архив")
    kb.button(text="🗑 Удалить свои сохранённые идеи")
    kb.button(text="💾 Сохранить идею")
    kb.button(text="💖 Поддержка разработчика")
    kb.adjust(1)
    return kb.as_markup(resize_keyboard=True)

def category_keyboard():
    kb = ReplyKeyboardBuilder()
    for cat, emoji in CATEGORIES.items():
        kb.button(text=f"{emoji} {cat}")
    kb.button(text="⬅️ В меню")
    kb.adjust(1)
    return kb.as_markup(resize_keyboard=True)

def idea_inline_buttons():
    kb = InlineKeyboardBuilder()
    kb.button(text="💡 Новая идея", callback_data="new_idea")
    kb.button(text="⬅️ В меню", callback_data="back_menu")
    kb.adjust(1)
    return kb.as_markup()

# ------------------ Обработчики ------------------
@router.message(Command("start"))
async def start(message: Message):
    await message.answer("Привет! Выбери действие:", reply_markup=main_menu_keyboard(message.from_user.id))

@router.message(lambda m: m.text == "💡 Получить идею")
async def choose_category(message: Message):
    await message.answer("Выбери категорию:", reply_markup=category_keyboard())

@router.message(lambda m: any(cat in m.text for cat in CATEGORIES))
async def send_idea(message: Message):
    category = next((cat for cat in CATEGORIES if cat in message.text), None)
    if not category:
        await message.answer("Категория не распознана.", reply_markup=main_menu_keyboard(message.from_user.id))
        return
    user_last_category[message.from_user.id] = category
    await type_and_replace(
        message.chat.id,
        idea_text_func=lambda: get_idea_for_user(message.from_user.id, category, message),
        user_obj=message,
        reply_markup=idea_inline_buttons()
    )

@router.message(lambda m: m.text == "⬅️ В меню")
async def back_to_menu(message: Message):
    await message.answer("Возвращаемся в главное меню:", reply_markup=main_menu_keyboard(message.from_user.id))

@router.message(lambda m: m.text == "💾 Сохранить идею")
async def save_idea(message: Message):
    idea = user_last_idea.get(message.from_user.id)
    if idea:
        await save_user_idea(message.from_user.id, idea)
        await log_action(message, "Сохранил идею", idea)
        await message.answer("💾 Идея успешно сохранена!", reply_markup=main_menu_keyboard(message.from_user.id))
    else:
        await message.answer("⚠️ Сначала выбери категорию и получи идею.", reply_markup=main_menu_keyboard(message.from_user.id))

@router.message(lambda m: m.text == "📂 Сохранённые идеи")
async def show_saved_ideas(message: Message):
    async with aiosqlite.connect(ARCHIVE_DB) as db:
        cursor = await db.execute("SELECT content FROM user_saved WHERE user_id = ?", (message.from_user.id,))
        rows = await cursor.fetchall()
    if not rows:
        await message.answer("📭 У тебя ещё нет сохранённых идей.", reply_markup=main_menu_keyboard(message.from_user.id))
        return
    text = "\n\n".join([r[0] for r in rows])
    await message.answer(f"📂 <b>Твои сохранённые идеи:</b>\n\n{text}", parse_mode="HTML", reply_markup=main_menu_keyboard(message.from_user.id))

@router.message(lambda m: m.text == "🗑 Удалить свои сохранённые идеи")
async def delete_saved_ideas(message: Message):
    async with aiosqlite.connect(ARCHIVE_DB) as db:
        await db.execute("DELETE FROM user_saved WHERE user_id = ?", (message.from_user.id,))
        await db.commit()
    await message.answer("🗑 Все твои сохранённые идеи удалены.", reply_markup=main_menu_keyboard(message.from_user.id))
    await log_action(message, "Удалил все свои сохранённые идеи")

@router.message(lambda m: m.text == "💖 Поддержка разработчика")
async def support_dev(message: Message):
    support_text = "Спасибо за поддержку! Поддержать можно здесь: https://messenger.online.sberbank.ru/sl/XWEKqHuVL9uS7tXSl"
    await message.answer(support_text, reply_markup=main_menu_keyboard(message.from_user.id))

@router.message(lambda m: m.text == "📥 Авторассылка")
async def toggle_auto(message: Message):
    user_id = message.from_user.id
    if user_id in auto_subscribers:
        auto_subscribers.remove(user_id)
        await message.answer("Авторассылка отключена.", reply_markup=main_menu_keyboard(user_id))
    else:
        auto_subscribers.add(user_id)
        await message.answer("Авторассылка включена.", reply_markup=main_menu_keyboard(user_id))

@router.callback_query(lambda c: True)
async def callbacks(call: CallbackQuery):
    if call.data == "new_idea":
        category = user_last_category.get(call.from_user.id, random.choice(list(CATEGORIES.keys())))
        await type_and_replace(
            call.message.chat.id,
            idea_text_func=lambda: get_idea_for_user(call.from_user.id, category, call),
            user_obj=call,
            reply_markup=idea_inline_buttons()
        )
    elif call.data == "back_menu":
        await call.message.edit_text("Главное меню:", reply_markup=None)
        await call.message.answer("Выберите действие:", reply_markup=main_menu_keyboard(call.from_user.id))
    await call.answer()

# ------------------ Очистка кеша и архива ------------------
@router.message(lambda m: m.text == "🗑 Очистить кеш и архив")
async def clear_cache_archive(message: Message):
    if message.from_user.id != OWNER_ID:
        await message.answer("❌ Только владелец может использовать эту кнопку.")
        return
    for db_file in [CACHE_DB, ARCHIVE_DB]:
        if os.path.exists(db_file):
            os.remove(db_file)
    await init_databases()
    await message.answer("✅ Базы данных очищены и пересозданы", reply_markup=main_menu_keyboard(message.from_user.id))
    await log_action(message, "Очистил кеш и архив (владелец)")

# ------------------ Авторассылка ------------------
async def scheduled_idea_send():
    for user_id in auto_subscribers:
        for category in CATEGORIES.keys():
            await type_and_replace(
                user_id,
                idea_text_func=lambda: get_idea_for_user(user_id, category),
                reply_markup=idea_inline_buttons()
            )
            await asyncio.sleep(1)

# ------------------ Основная функция ------------------
async def main():
    await init_databases()
    scheduler = AsyncIOScheduler()
    scheduler.add_job(lambda: asyncio.create_task(scheduled_idea_send()), 'cron', hour=9, minute=0)
    scheduler.add_job(lambda: asyncio.create_task(scheduled_idea_send()), 'cron', hour=13, minute=0)
    scheduler.add_job(lambda: asyncio.create_task(scheduled_idea_send()), 'cron', hour=18, minute=0)
    scheduler.start()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())

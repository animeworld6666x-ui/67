import asyncio
import sqlite3
import time
import re
import io
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders
from datetime import datetime
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
import requests
from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from PIL import Image, ImageDraw
import os

# ========== НАСТРОЙКИ ==========
TOKEN = "8924965576:AAFDrB6Tdb0s_NExdT-ZBtUht5WdGI6slWM"

# Настройки почты (для отправки)
EMAIL_SENDER = "ваша_почта@gmail.com"
EMAIL_PASSWORD = "пароль_приложения"  # Получить в Google: https://myaccount.google.com/apppasswords
EMAIL_SMTP_SERVER = "smtp.gmail.com"
EMAIL_SMTP_PORT = 587

CHECK_INTERVAL = 1800  # 30 минут


# ========== БАЗА ДАННЫХ ==========
def init_db():
    conn = sqlite3.connect("prices.db")
    cur = conn.cursor()

    # Таблица товаров
    cur.execute("""
        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            url TEXT,
            offer_id TEXT,
            last_price REAL,
            name TEXT
        )
    """)

    # Таблица пользователей (с настройками)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            email TEXT,
            email_enabled INTEGER DEFAULT 0,
            telegram_enabled INTEGER DEFAULT 1
        )
    """)

    conn.commit()
    conn.close()


def add_user(user_id):
    conn = sqlite3.connect("prices.db")
    cur = conn.cursor()
    cur.execute(
        "INSERT OR IGNORE INTO users (user_id, email_enabled, telegram_enabled) VALUES (?, 0, 1)",
        (user_id,)
    )
    conn.commit()
    conn.close()


def update_user_email(user_id, email):
    conn = sqlite3.connect("prices.db")
    cur = conn.cursor()
    cur.execute("INSERT OR REPLACE INTO users (user_id, email, email_enabled) VALUES (?, ?, 1)",
                (user_id, email))
    conn.commit()
    conn.close()


def get_user_settings(user_id):
    conn = sqlite3.connect("prices.db")
    cur = conn.cursor()
    cur.execute("SELECT email, email_enabled, telegram_enabled FROM users WHERE user_id=?", (user_id,))
    result = cur.fetchone()
    conn.close()
    if result:
        return {"email": result[0], "email_enabled": bool(result[1]), "telegram_enabled": bool(result[2])}
    return {"email": None, "email_enabled": False, "telegram_enabled": True}


def toggle_email(user_id, enabled):
    conn = sqlite3.connect("prices.db")
    cur = conn.cursor()
    cur.execute("UPDATE users SET email_enabled=? WHERE user_id=?", (1 if enabled else 0, user_id))
    conn.commit()
    conn.close()


def toggle_telegram(user_id, enabled):
    conn = sqlite3.connect("prices.db")
    cur = conn.cursor()
    cur.execute("UPDATE users SET telegram_enabled=? WHERE user_id=?", (1 if enabled else 0, user_id))
    conn.commit()
    conn.close()


def add_item(user_id, url, offer_id, name=""):
    conn = sqlite3.connect("prices.db")
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO items (user_id, url, offer_id, last_price, name) VALUES (?, ?, ?, ?, ?)",
        (user_id, url, offer_id, None, name)
    )
    conn.commit()
    conn.close()


def get_items(user_id):
    conn = sqlite3.connect("prices.db")
    cur = conn.cursor()
    cur.execute("SELECT url, offer_id, last_price, name, id FROM items WHERE user_id=?", (user_id,))
    items = cur.fetchall()
    conn.close()
    return items


def get_all_items():
    conn = sqlite3.connect("prices.db")
    cur = conn.cursor()
    cur.execute("SELECT user_id, url, offer_id, last_price, name FROM items")
    items = cur.fetchall()
    conn.close()
    return items


def update_price(offer_id, price):
    conn = sqlite3.connect("prices.db")
    cur = conn.cursor()
    cur.execute("UPDATE items SET last_price=? WHERE offer_id=?", (price, offer_id))
    conn.commit()
    conn.close()


def delete_item(user_id, item_id):
    conn = sqlite3.connect("prices.db")
    cur = conn.cursor()
    cur.execute("DELETE FROM items WHERE user_id=? AND id=?", (user_id, item_id))
    conn.commit()
    conn.close()


def extract_offer_id(url):
    match = re.search(r'/product/(\d+)', url)
    return match.group(1) if match else None


# ========== ОТПРАВКА ПОЧТЫ ==========
def send_email(to_email, subject, body, attachment=None):
    """Отправляет письмо с вложением"""
    try:
        msg = MIMEMultipart()
        msg["From"] = EMAIL_SENDER
        msg["To"] = to_email
        msg["Subject"] = subject

        msg.attach(MIMEText(body, "html"))

        # Если есть вложение
        if attachment:
            part = MIMEBase('application', 'octet-stream')
            part.set_payload(attachment)
            encoders.encode_base64(part)
            part.add_header('Content-Disposition', f'attachment; filename="price.png"')
            msg.attach(part)

        with smtplib.SMTP(EMAIL_SMTP_SERVER, EMAIL_SMTP_PORT) as server:
            server.starttls()
            server.login(EMAIL_SENDER, EMAIL_PASSWORD)
            server.send_message(msg)

        return True
    except Exception as e:
        print(f"Ошибка отправки письма: {e}")
        return False


# ========== ПАРСИНГ ==========
def setup_driver():
    options = Options()
    options.add_argument('--headless')
    options.add_argument('--no-sandbox')
    options.add_argument('--disable-dev-shm-usage')
    options.add_argument('--disable-gpu')
    options.add_argument('--window-size=1920,1080')
    driver = webdriver.Chrome(options=options)
    return driver


def get_price_and_screenshot(url):
    driver = setup_driver()
    try:
        driver.get(url)
        time.sleep(3)

        price = None
        price_element = None
        try:
            price_element = WebDriverWait(driver, 10).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, 'span[data-auto="price"]'))
            )
            price_text = price_element.text.replace(" ", "").replace("₽", "").replace(",", ".").strip()
            numbers = re.findall(r'[\d.]+', price_text)
            if numbers:
                price = float(numbers[0])
        except:
            try:
                price_element = driver.find_element(By.CSS_SELECTOR, 'span.price')
                price_text = price_element.text.replace(" ", "").replace("₽", "").replace(",", ".").strip()
                numbers = re.findall(r'[\d.]+', price_text)
                if numbers:
                    price = float(numbers[0])
            except:
                pass

        name = ""
        try:
            name_element = driver.find_element(By.CSS_SELECTOR, 'h1')
            name = name_element.text[:100]
        except:
            pass

        screenshot = driver.get_screenshot_as_png()

        if price_element:
            img = Image.open(io.BytesIO(screenshot))
            location = price_element.location
            size = price_element.size
            left = max(0, location['x'] - 50)
            top = max(0, location['y'] - 20)
            right = min(img.width, location['x'] + size['width'] + 50)
            bottom = min(img.height, location['y'] + size['height'] + 20)
            cropped = img.crop((left, top, right, bottom))
            draw = ImageDraw.Draw(cropped)
            draw.rectangle([0, 0, cropped.width - 1, cropped.height - 1], outline="red", width=5)
            buf = io.BytesIO()
            cropped.save(buf, format='PNG')
            buf.seek(0)
            screenshot_bytes = buf.getvalue()
        else:
            img = Image.open(io.BytesIO(screenshot))
            draw = ImageDraw.Draw(img)
            draw.rectangle([0, 0, img.width - 1, img.height - 1], outline="red", width=10)
            buf = io.BytesIO()
            img.save(buf, format='PNG')
            buf.seek(0)
            screenshot_bytes = buf.getvalue()

        driver.quit()
        return price, name, screenshot_bytes

    except Exception as e:
        print(f"Ошибка: {e}")
        driver.quit()
        return None, "", None


def get_price_simple(url):
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    try:
        r = requests.get(url, headers=headers, timeout=10)
        soup = BeautifulSoup(r.text, "html.parser")
        price_tag = soup.find("span", {"data-auto": "price"})
        if not price_tag:
            price_tag = soup.find("span", class_="price")
        if not price_tag:
            return None
        raw = price_tag.text.replace(" ", "").replace("₽", "").replace(",", ".").strip()
        numbers = re.findall(r'[\d.]+', raw)
        if numbers:
            return float(numbers[0])
        return None
    except:
        return None


# ========== КЛАВИАТУРЫ ==========
def main_menu():
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить товар", callback_data="add")],
        [InlineKeyboardButton(text="📋 Мои товары", callback_data="list")],
        [InlineKeyboardButton(text="⚙️ Настройки", callback_data="settings")],
        [InlineKeyboardButton(text="🔄 Проверить сейчас", callback_data="check")],
        [InlineKeyboardButton(text="❓ Помощь", callback_data="help")]
    ])
    return keyboard


def settings_menu(email, email_enabled, telegram_enabled):
    email_status = "✅ Включена" if email_enabled else "❌ Выключена"
    tg_status = "✅ Включены" if telegram_enabled else "❌ Выключены"

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"📧 Почта: {email_status}", callback_data="toggle_email")],
        [InlineKeyboardButton(text=f"📱 Telegram: {tg_status}", callback_data="toggle_telegram")],
        [InlineKeyboardButton(text="✉️ Изменить email", callback_data="change_email")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="back_to_menu")]
    ])
    return keyboard


def item_actions(item_id):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑️ Удалить", callback_data=f"delete_{item_id}")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="back_to_list")]
    ])
    return keyboard


# ========== БОТ ==========
bot = Bot(token=TOKEN)
dp = Dispatcher()


@dp.message(Command("start"))
async def start(msg: types.Message):
    add_user(msg.from_user.id)
    await msg.answer(
        "🛍️ <b>Добро пожаловать в Price Tracker!</b>\n\n"
        "Я слежу за ценами на Яндекс.Маркете и присылаю уведомления\n"
        "при <b>повышении</b> цены.\n\n"
        "📌 <b>Настройки:</b> можно включить отправку на почту\n\n"
        "👇 Выберите действие:",
        parse_mode="HTML",
        reply_markup=main_menu()
    )


@dp.callback_query(lambda c: c.data == "settings")
async def settings_callback(callback: types.CallbackQuery):
    settings = get_user_settings(callback.from_user.id)

    text = (
        "⚙️ <b>Настройки уведомлений</b>\n\n"
        f"📧 <b>Email:</b> {settings['email'] or 'Не указан'}\n"
        f"📧 <b>Отправка на почту:</b> {'✅ Включена' if settings['email_enabled'] else '❌ Выключена'}\n"
        f"📱 <b>Отправка в Telegram:</b> {'✅ Включена' if settings['telegram_enabled'] else '❌ Выключена'}\n\n"
        "Нажмите на кнопку, чтобы изменить настройку"
    )

    await callback.message.edit_text(
        text,
        parse_mode="HTML",
        reply_markup=settings_menu(
            settings['email'],
            settings['email_enabled'],
            settings['telegram_enabled']
        )
    )
    await callback.answer()


@dp.callback_query(lambda c: c.data == "toggle_email")
async def toggle_email_callback(callback: types.CallbackQuery):
    settings = get_user_settings(callback.from_user.id)

    if not settings['email']:
        await callback.answer("❌ Сначала укажите email в настройках!")
        return

    new_state = not settings['email_enabled']
    toggle_email(callback.from_user.id, new_state)

    await callback.answer(f"📧 Почта {'включена' if new_state else 'выключена'}")
    await settings_callback(callback)


@dp.callback_query(lambda c: c.data == "toggle_telegram")
async def toggle_telegram_callback(callback: types.CallbackQuery):
    settings = get_user_settings(callback.from_user.id)
    new_state = not settings['telegram_enabled']
    toggle_telegram(callback.from_user.id, new_state)

    await callback.answer(f"📱 Telegram {'включен' if new_state else 'выключен'}")
    await settings_callback(callback)


@dp.callback_query(lambda c: c.data == "change_email")
async def change_email_callback(callback: types.CallbackQuery):
    await callback.message.edit_text(
        "✉️ <b>Введите ваш email</b>\n\n"
        "Пример: <code>user@example.com</code>\n\n"
        "Напишите email в чат",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="settings")]
        ])
    )
    await callback.answer()


@dp.message(lambda msg: msg.text and "@" in msg.text and "." in msg.text)
async def handle_email(msg: types.Message):
    # Проверяем, что пользователь в режиме смены email
    # Просто обновляем email при любом сообщении с @
    email = msg.text.strip()
    if re.match(r'^[\w\.-]+@[\w\.-]+\.\w+$', email):
        update_user_email(msg.from_user.id, email)
        await msg.answer(
            f"✅ <b>Email сохранён!</b>\n\n"
            f"📧 {email}\n\n"
            "Не забудьте включить отправку на почту в настройках.",
            parse_mode="HTML",
            reply_markup=main_menu()
        )
    else:
        await msg.answer(
            "❌ <b>Неверный формат email</b>\n\n"
            "Попробуйте ещё раз или нажмите «Отмена»",
            parse_mode="HTML"
        )


@dp.callback_query(lambda c: c.data == "add")
async def add_callback(callback: types.CallbackQuery):
    await callback.message.edit_text(
        "🔗 <b>Отправьте ссылку на товар</b>\n\n"
        "Пример:\n"
        "<code>https://market.yandex.ru/product/1234567890</code>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")]
        ])
    )
    await callback.answer()


@dp.callback_query(lambda c: c.data == "cancel")
async def cancel_callback(callback: types.CallbackQuery):
    await callback.message.edit_text(
        "✅ Действие отменено",
        reply_markup=main_menu()
    )
    await callback.answer()


@dp.message(lambda msg: msg.text and "market.yandex.ru" in msg.text)
async def handle_url(msg: types.Message):
    url = msg.text.strip()
    offer_id = extract_offer_id(url)

    if not offer_id:
        await msg.answer(
            "❌ <b>Не удалось распознать товар</b>",
            parse_mode="HTML",
            reply_markup=main_menu()
        )
        return

    items = get_items(msg.from_user.id)
    for item in items:
        if item[1] == offer_id:
            await msg.answer(
                f"⚠️ <b>Товар уже добавлен!</b>",
                parse_mode="HTML",
                reply_markup=main_menu()
            )
            return

    status_msg = await msg.answer("🔄 <b>Получаю информацию...</b>", parse_mode="HTML")

    price, name, screenshot = get_price_and_screenshot(url)

    if price and screenshot:
        add_item(msg.from_user.id, url, offer_id, name)
        update_price(offer_id, price)

        photo = types.BufferedInputFile(screenshot, filename="price.png")
        await msg.answer_photo(
            photo=photo,
            caption=(
                f"✅ <b>Товар добавлен!</b>\n\n"
                f"📦 <b>Название:</b> {name[:50]}\n"
                f"💰 <b>Цена:</b> {price:.2f} ₽"
            ),
            parse_mode="HTML"
        )
        await status_msg.delete()
        await msg.answer("📋 <b>Главное меню</b>", parse_mode="HTML", reply_markup=main_menu())
    else:
        await status_msg.edit_text(
            "❌ <b>Не удалось получить цену</b>",
            parse_mode="HTML",
            reply_markup=main_menu()
        )


@dp.callback_query(lambda c: c.data == "list")
async def list_callback(callback: types.CallbackQuery):
    items = get_items(callback.from_user.id)

    if not items:
        await callback.message.edit_text(
            "📭 <b>У вас нет товаров</b>",
            parse_mode="HTML",
            reply_markup=main_menu()
        )
        await callback.answer()
        return

    text = "📋 <b>Ваши товары</b>\n\n"
    for url, offer_id, price, name, item_id in items:
        price_text = f"{price:.2f} ₽" if price else "❓ не проверена"
        name_text = name[:30] if name else "Без названия"
        text += f"▫️ <b>{name_text}</b>\n"
        text += f"   💰 {price_text}\n"
        text += f"   🆔 <code>{offer_id}</code>\n\n"

    await callback.message.edit_text(
        text,
        parse_mode="HTML",
        disable_web_page_preview=True,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="◀️ Назад", callback_data="back_to_menu")]
        ])
    )
    await callback.answer()


@dp.callback_query(lambda c: c.data.startswith("delete_"))
async def delete_callback(callback: types.CallbackQuery):
    item_id = int(callback.data.split("_")[1])
    delete_item(callback.from_user.id, item_id)
    await callback.message.edit_text(
        "✅ <b>Товар удалён</b>",
        parse_mode="HTML",
        reply_markup=main_menu()
    )
    await callback.answer()


@dp.callback_query(lambda c: c.data == "back_to_menu")
async def back_to_menu(callback: types.CallbackQuery):
    await callback.message.edit_text(
        "📋 <b>Главное меню</b>",
        parse_mode="HTML",
        reply_markup=main_menu()
    )
    await callback.answer()


@dp.callback_query(lambda c: c.data == "check")
async def check_callback(callback: types.CallbackQuery):
    await callback.message.edit_text("🔄 <b>Проверяю цены...</b>", parse_mode="HTML")
    await check_prices()
    await callback.message.edit_text(
        "✅ <b>Проверка завершена!</b>",
        parse_mode="HTML",
        reply_markup=main_menu()
    )
    await callback.answer()


@dp.callback_query(lambda c: c.data == "help")
async def help_callback(callback: types.CallbackQuery):
    await callback.message.edit_text(
        "❓ <b>Помощь</b>\n\n"
        "📌 <b>Как добавить товар:</b>\n"
        "Нажмите «➕ Добавить товар» и отправьте ссылку\n\n"
        "📌 <b>Настройки:</b>\n"
        "• Включить/выключить уведомления в Telegram\n"
        "• Включить/выключить отправку на почту\n"
        "• Указать email для уведомлений\n\n"
        "📌 <b>Уведомления:</b>\n"
        "При повышении цены придёт фото с ценой\n"
        "в Telegram и/или на почту",
        parse_mode="HTML",
        reply_markup=main_menu()
    )
    await callback.answer()


@dp.message(Command("check"))
async def check_command(msg: types.Message):
    await msg.answer("🔄 Проверяю цены...")
    await check_prices()
    await msg.answer("✅ Проверка завершена!", reply_markup=main_menu())


# ========== МОНИТОРИНГ ==========
async def check_prices():
    items = get_all_items()

    for user_id, url, offer_id, last_price, name in items:
        current_price = get_price_simple(url)

        if current_price is None:
            continue

        if last_price is None:
            update_price(offer_id, current_price)
            print(f"Первая цена для {offer_id}: {current_price} ₽")

        elif current_price > last_price:
            print(f"⚠️ Цена повысилась! {offer_id}: {last_price} -> {current_price}")

            # Получаем настройки пользователя
            settings = get_user_settings(user_id)

            # Делаем скриншот
            _, _, screenshot = get_price_and_screenshot(url)

            # Формируем сообщение
            text = (
                f"🚨 <b>ЦЕНА ПОВЫСИЛАСЬ!</b>\n\n"
                f"📦 <b>Товар:</b> {name[:50]}\n"
                f"📉 <b>Было:</b> {last_price:.2f} ₽\n"
                f"📈 <b>Стало:</b> {current_price:.2f} ₽\n"
                f"📊 <b>Разница:</b> +{current_price - last_price:.2f} ₽\n"
                f"🔗 <a href='{url}'>Перейти к товару</a>"
            )

            # Отправка в Telegram
            if settings['telegram_enabled']:
                try:
                    if screenshot:
                        photo = types.BufferedInputFile(screenshot, filename="price.png")
                        await bot.send_photo(
                            chat_id=user_id,
                            photo=photo,
                            caption=text,
                            parse_mode="HTML"
                        )
                    else:
                        await bot.send_message(
                            chat_id=user_id,
                            text=text,
                            parse_mode="HTML"
                        )
                except Exception as e:
                    print(f"Ошибка отправки в Telegram: {e}")

            # Отправка на почту
            if settings['email_enabled'] and settings['email']:
                try:
                    email_text = text.replace("<b>", "").replace("</b>", "").replace("\n", "<br>")
                    subject = f"⚠️ Цена повысилась! {name[:30]}"

                    send_email(
                        to_email=settings['email'],
                        subject=subject,
                        body=email_text,
                        attachment=screenshot if screenshot else None
                    )
                    print(f"Письмо отправлено на {settings['email']}")
                except Exception as e:
                    print(f"Ошибка отправки письма: {e}")

            # Обновляем цену
            update_price(offer_id, current_price)


async def monitor_loop():
    while True:
        print(f"🔄 Проверка цен... {datetime.now().strftime('%H:%M:%S')}")
        await check_prices()
        print(f"⏳ Следующая проверка через {CHECK_INTERVAL // 60} минут")
        await asyncio.sleep(CHECK_INTERVAL)


# ========== ЗАПУСК ==========
async def main():
    init_db()
    print("🤖 Бот запущен!")

    await asyncio.gather(
        dp.start_polling(bot),
        monitor_loop()
    )


if __name__ == "__main__":
    asyncio.run(main())
import os
import sys
import base64
import requests
import json
from dotenv import load_dotenv
import telebot
from google import genai
from google.genai import types

# Load environment variables
basedir = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(basedir, '.env'))

# Check bot token
BOT_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN', '').strip()
if not BOT_TOKEN or BOT_TOKEN == 'YOUR_TELEGRAM_BOT_TOKEN_HERE' or ":" not in BOT_TOKEN:
    print("\n" + "="*60)
    print("Error: Please set a valid TELEGRAM_BOT_TOKEN in your .env file!")
    print("The token must contain a colon ':' (Example: 123456:ABC-def...)")
    print("="*60 + "\n")
    sys.exit(1)

# Import DB and Models from app
try:
    from app import app, db, User, Chat
except ImportError as e:
    print(f"Error importing from app: {e}")
    sys.exit(1)

# Initialize telebot
bot = telebot.TeleBot(BOT_TOKEN)

# Pricing plan details message
PRICING_TEXT = (
    "⚠️ **لقد استنفدت جميع محاولاتك المجانية!** 🎁\n\n"
    "للاستمرار في استخدام البوت، يمكنك الاشتراك في **الخطة الاحترافية (Pro)**:\n\n"
    "📊 **ميزات الخطة الاحترافية:**\n"
    "• 💰 السعر: **1 دولار فقط (أو 1,500 دينار عراقي)** شهرياً.\n"
    "• 🚀 محاولات غير محدودة للذكاء الاصطناعي (∞).\n"
    "• ⚡ استجابة سريعة جداً.\n"
    "• 💬 حفظ تاريخ المحادثات.\n\n"
    "💸 **طرق الدفع المتوفرة:**\n"
    "• 📱 **زين كاش:** أرسل المبلغ إلى الرقم `07800000000`\n"
    "• 💳 **آسيا حوالة:** أرسل المبلغ إلى الرقم `07700000000`\n"
    "• 🪙 **USDT (TRC20):** `TCk...your_wallet...`\n\n"
    "📝 **كيفية التفعيل:**\n"
    "بعد تحويل المبلغ، **قم بإرسال صورة الوصل أو لقطة الشاشة (Screenshot)** هنا مباشرة إلى هذا البوت وسنقوم بتفعيل حسابك فوراً! 📤"
)

# To track pending proof uploads
pending_proofs = {}

def get_or_create_user(chat_id, username_tg):
    username = f"tg_{chat_id}"
    with app.app_context():
        user = User.query.filter_by(username=username).first()
        if not user:
            # Create a new user with 5 free attempts
            user = User(
                username=username,
                password="telegram_user_hashed",  # Dummy password
                free_attempts=5,
                is_premium=False
            )
            db.session.add(user)
            db.session.commit()
            print(f"Created new database user for Telegram: {username}")
            # Re-query inside session to attach to active session
            user = User.query.filter_by(username=username).first()
        return user

def call_ai(user_message, image_data=None):
    # Priority 1: Direct Gemini (Fastest if key is valid)
    gemini_key = os.getenv('GEMINI_API_KEY', '').strip()
    if gemini_key and len(gemini_key) > 20:
        try:
            client = genai.Client(api_key=gemini_key)
            contents = []
            if user_message: contents.append(user_message)
            if image_data and "," in image_data:
                header, encoded = image_data.split(",", 1)
                img_bytes = base64.b64decode(encoded)
                mime = header.split(";")[0].split(":")[1]
                contents.append(types.Part.from_bytes(data=img_bytes, mime_type=mime))
            
            response = client.models.generate_content(
                model='gemini-1.5-flash',
                contents=contents,
                config=types.GenerateContentConfig(max_output_tokens=1000)
            )
            if response.text:
                return response.text
        except Exception as e:
            print(f"Gemini Error: {e}")

    # Priority 2: OpenRouter (Reliable Fallback)
    api_key = os.getenv('AI_API_KEY') or os.getenv('GROQ_API_KEY')
    if api_key:
        api_key = api_key.replace('"', '').replace("'", "").strip()
        try:
            content = []
            if user_message: content.append({"type": "text", "text": user_message})
            model_name = "google/gemini-2.0-flash-exp:free" if image_data else "deepseek/deepseek-chat"
            if image_data:
                content.append({"type": "image_url", "image_url": {"url": image_data}})

            response = requests.post(
                url="https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                data=json.dumps({"model": model_name, "messages": [{"role": "user", "content": content}]}),
                timeout=15
            )
            result = response.json()
            if 'choices' in result:
                return result['choices'][0]['message']['content']
        except Exception as e:
            print(f"OpenRouter Error: {e}")

    return None

def save_chat_to_db(user_id, role, content):
    with app.app_context():
        chat = Chat(user_id=user_id, role=role, content=content)
        db.session.add(chat)
        db.session.commit()

def decrement_attempts(user_id):
    with app.app_context():
        user = db.session.get(User, user_id)
        if user and not user.is_premium:
            user.free_attempts -= 1
            db.session.commit()
            return user.free_attempts
        return '∞'

def safe_reply(message, text):
    try:
        # Try sending with Markdown
        bot.reply_to(message, text, parse_mode='Markdown')
    except Exception as e:
        print(f"Failed to send with Markdown, trying plain text: {e}")
        try:
            # Fallback to plain text
            bot.reply_to(message, text)
        except Exception as e2:
            print(f"Failed to send reply completely: {e2}")

@bot.message_handler(commands=['start', 'help'])
def send_welcome(message):
    tg_username = message.from_user.username or message.from_user.first_name
    user = get_or_create_user(message.chat.id, tg_username)
    
    with app.app_context():
        # Query again to get fresh data
        db_user = db.session.get(User, user.id)
        attempts = db_user.free_attempts if not db_user.is_premium else '∞'
        premium_status = "نشط ✨" if db_user.is_premium else "غير نشط ❌"

    welcome_text = (
        f"مرحباً بك {message.from_user.first_name} في بوت ذكاء AI العراقي! 🤖🇮🇶\n\n"
        f"هذا البوت مرتبط بحسابك على المنصة.\n"
        f"📊 **حالة حسابك:**\n"
        f"- المحاولات المتبقية: {attempts} محاولة مجانية 🎁\n"
        f"- الاشتراك المميز: {premium_status}\n\n"
        f"يمكنك إرسال أي سؤال نصي، أو إرسال صورة وسؤالك معها وسيقوم الذكاء الاصطناعي بالإجابة عليك فوراً! 🚀"
    )
    bot.reply_to(message, welcome_text)

@bot.message_handler(content_types=['text'])
def handle_text(message):
    tg_username = message.from_user.username or message.from_user.first_name
    user = get_or_create_user(message.chat.id, tg_username)
    
    with app.app_context():
        db_user = db.session.get(User, user.id)
        is_premium = db_user.is_premium
        free_attempts = db_user.free_attempts

    if not is_premium and free_attempts <= 0:
        bot.reply_to(message, PRICING_TEXT, parse_mode='Markdown')
        return

    # Check if this is an image generation request
    is_img_req = False
    img_keywords = ["ارسم", "صورة لـ", "توليد صورة", "صمم", "draw ", "generate image", "image of", "make an image of"]
    clean_msg = message.text.strip().lower()
    prompt_desc = ""
    for kw in img_keywords:
        if clean_msg.startswith(kw):
            is_img_req = True
            prompt_desc = message.text[len(kw):].strip()
            break

    if is_img_req and prompt_desc:
        # Indicate uploading photo action
        bot.send_chat_action(message.chat.id, 'upload_photo')
        
        # Save user message to database
        save_chat_to_db(user.id, 'user', message.text)
        
        # Translate/enhance prompt
        enhanced_prompt_req = f"Translate the following description into a highly detailed English image generation prompt. Output ONLY the English prompt text, without any explanations, prefixes or introductions: {prompt_desc}"
        
        english_prompt = call_ai(enhanced_prompt_req)
        if not english_prompt:
            english_prompt = prompt_desc
            
        import urllib.parse
        encoded_prompt = urllib.parse.quote(english_prompt)
        image_url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?width=1024&height=1024&nologo=true&private=true"
        
        try:
            bot.send_photo(message.chat.id, image_url, caption=f"🎨 إليك الصورة التي قمت بتوليدها لـ: {prompt_desc}")
            save_chat_to_db(user.id, 'assistant', f"[صورة مولدة] {image_url}")
            decrement_attempts(user.id)
        except Exception as e:
            print(f"Error sending generated image to telegram: {e}")
            bot.reply_to(message, "عذراً، فشل توليد الصورة حالياً. يرجى المحاولة لاحقاً.")
        return

    # Indicate typing status
    bot.send_chat_action(message.chat.id, 'typing')
    
    # Save user message to database
    save_chat_to_db(user.id, 'user', message.text)
    
    # Call AI
    ai_response = call_ai(message.text)
    
    if ai_response:
        # Save AI response to DB
        save_chat_to_db(user.id, 'assistant', ai_response)
        # Decrement attempts
        remaining = decrement_attempts(user.id)
        
        # Send reply
        safe_reply(message, ai_response)
    else:
        bot.reply_to(message, "عذراً، جميع المحركات مشغولة حالياً. الرجاء المحاولة مرة أخرى لاحقاً.")

@bot.message_handler(content_types=['photo'])
def handle_photo(message):
    tg_username = message.from_user.username or message.from_user.first_name
    user = get_or_create_user(message.chat.id, tg_username)
    
    with app.app_context():
        db_user = db.session.get(User, user.id)
        is_premium = db_user.is_premium
        free_attempts = db_user.free_attempts

    if not is_premium and free_attempts <= 0:
        # Get the photo file ID for payment verification confirmation
        photo = message.photo[-1]
        pending_proofs[message.chat.id] = photo.file_id
        
        markup = telebot.types.InlineKeyboardMarkup()
        btn_confirm = telebot.types.InlineKeyboardButton("نعم، أرسل الإثبات للمراجعة 📤", callback_data="confirm_proof")
        btn_cancel = telebot.types.InlineKeyboardButton("إلغاء ❌", callback_data="cancel_proof")
        markup.add(btn_confirm, btn_cancel)
        
        bot.reply_to(message, "❓ هل هذه الصورة هي إثبات دفع لتفعيل الاشتراك بقيمة 1 دولار؟", reply_markup=markup)
        return

    # Indicate typing status
    bot.send_chat_action(message.chat.id, 'typing')
    
    # Get the best photo size
    photo = message.photo[-1]
    file_info = bot.get_file(photo.file_id)
    
    try:
        downloaded_file = bot.download_file(file_info.file_path)
        encoded_image = base64.b64encode(downloaded_file).decode('utf-8')
        image_data = f"data:image/jpeg;base64,{encoded_image}"
    except Exception as e:
        print(f"Error downloading photo: {e}")
        bot.reply_to(message, "حدث خطأ أثناء تحميل الصورة. الرجاء المحاولة مرة أخرى.")
        return

    caption = message.caption or "صف هذه الصورة بالتفصيل"
    
    # Save user message (image caption) to database
    save_chat_to_db(user.id, 'user', f"[صورة] {caption}")
    
    # Call AI with image
    ai_response = call_ai(caption, image_data)
    
    if ai_response:
        # Save AI response to DB
        save_chat_to_db(user.id, 'assistant', ai_response)
        # Decrement attempts
        remaining = decrement_attempts(user.id)
        
        safe_reply(message, ai_response)
    else:
        bot.reply_to(message, "عذراً، فشل تحليل الصورة بالذكاء الاصطناعي. الرجاء المحاولة مرة أخرى.")

@bot.callback_query_handler(func=lambda call: call.data in ["confirm_proof", "cancel_proof"])
def callback_payment_proof(call):
    chat_id = call.message.chat.id
    tg_username = call.from_user.username or call.from_user.first_name
    user = get_or_create_user(chat_id, tg_username)

    if call.data == "confirm_proof":
        file_id = pending_proofs.get(chat_id)
        if not file_id:
            bot.answer_callback_query(call.id, "عذراً، لم يتم العثور على الصورة. يرجى المحاولة مجدداً.")
            bot.edit_message_text("❌ انتهت صلاحية الجلسة. يرجى إعادة إرسال الصورة.", chat_id, call.message.message_id)
            return

        bot.answer_callback_query(call.id, "جاري رفع الإثبات...")
        bot.edit_message_text("⏳ جاري تحميل الصورة وحفظها على السيرفر...", chat_id, call.message.message_id)
        
        try:
            file_info = bot.get_file(file_id)
            downloaded_file = bot.download_file(file_info.file_path)
            
            filename = f"tg_{user.id}_{int(datetime.now().timestamp())}_proof.jpg"
            upload_path = os.path.join(basedir, 'static', 'uploads', filename)
            
            # Ensure the directory exists
            os.makedirs(os.path.dirname(upload_path), exist_ok=True)
            
            with open(upload_path, 'wb') as new_file:
                new_file.write(downloaded_file)
                
            # Create transaction record in the DB
            from app import Transaction
            with app.app_context():
                new_transaction = Transaction(user_id=user.id, proof_image=filename, status='pending')
                db.session.add(new_transaction)
                db.session.commit()
                
            bot.edit_message_text(
                "✅ **تم إرسال إثبات الدفع بنجاح!**\n\n"
                "سيقوم المسؤول بمراجعة التحويل وتفعيل حسابك خلال ساعة كحد أقصى. شكراً لك! 🙏",
                chat_id, call.message.message_id, parse_mode='Markdown'
            )
        except Exception as e:
            print(f"Error handling proof callback: {e}")
            bot.edit_message_text("❌ حدث خطأ أثناء معالجة الصورة. يرجى المحاولة مجدداً.", chat_id, call.message.message_id)
        finally:
            pending_proofs.pop(chat_id, None)

    elif call.data == "cancel_proof":
        pending_proofs.pop(chat_id, None)
        bot.answer_callback_query(call.id, "تم الإلغاء")
        bot.edit_message_text("❌ تم إلغاء العملية.", chat_id, call.message.message_id)

if __name__ == '__main__':
    print("Telegram bot started successfully...")
    bot.infinity_polling()


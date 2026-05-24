import os
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from dotenv import load_dotenv
from werkzeug.middleware.proxy_fix import ProxyFix

from models import db, User, Chat, Transaction
from groq import Groq
from datetime import datetime, timedelta
from google import genai
from google.genai import types

basedir = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(basedir, '.env'))

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'dev-key-123')

app.config['SQLALCHEMY_DATABASE_URI'] = f'sqlite:///{os.path.join(basedir, "database.db")}'
app.config['UPLOAD_FOLDER'] = os.path.join(basedir, 'static', 'uploads')

db.init_app(app)
login_manager = LoginManager()
login_manager.login_view = 'login'
login_manager.init_app(app)

@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))

@app.context_processor
def inject_telegram():
    return {
        'telegram_username': os.getenv('TELEGRAM_USERNAME', 'hamodyhz')
    }

# Initialize Database
with app.app_context():
    db.create_all()
    # Create or update admin based on environment settings
    admin_username = os.getenv('ADMIN_USERNAME', 'hamodyhz')
    admin_password = os.getenv('ADMIN_PASSWORD', 'hassan12@')
    
    # Ensure our target admin exists and is set up correctly
    admin_user = User.query.filter_by(username=admin_username).first()
    if not admin_user:
        admin_user = User(
            username=admin_username,
            password=generate_password_hash(admin_password),
            is_admin=True,
            is_premium=True
        )
        db.session.add(admin_user)
    else:
        admin_user.is_admin = True
        admin_user.is_premium = True
        admin_user.password = generate_password_hash(admin_password)
    
    db.session.commit()
    
    # Demote any other users who are marked as admin
    other_admins = User.query.filter(User.username != admin_username, User.is_admin == True).all()
    for other in other_admins:
        other.is_admin = False
    if other_admins:
        db.session.commit()

# --- Routes ---

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        if User.query.filter_by(username=username).first():
            flash('اسم المستخدم موجود مسبقاً', 'error')
        else:
            new_user = User(username=username, password=generate_password_hash(password))
            db.session.add(new_user)
            db.session.commit()
            flash('تم إنشاء الحساب بنجاح، يمكنك تسجيل الدخول الآن', 'success')
            return redirect(url_for('login'))
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password, password):
            login_user(user)
            return redirect(url_for('chat_page'))
        flash('خطأ في اسم المستخدم أو كلمة المرور', 'error')
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('index'))

@app.route('/chat')
@login_required
def chat_page():
    return render_template('chat.html')

import requests
import json

@app.route('/api/chat', methods=['POST'])
@login_required
def api_chat():
    if not current_user.is_premium and current_user.free_attempts <= 0:
        return jsonify({'error': 'لقد استنفدت محاولاتك المجانية. يرجى الاشتراك بمبلغ 1 دولار فقط.'}), 403

    user_message = request.json.get('message')
    image_data = request.json.get('image')
    
    # Check if this is an image generation request
    is_img_req = False
    img_keywords = ["ارسم", "صورة لـ", "توليد صورة", "صمم", "draw ", "generate image", "image of", "make an image of"]
    clean_msg = user_message.strip().lower() if user_message else ""
    prompt_desc = ""
    for kw in img_keywords:
        if clean_msg.startswith(kw):
            is_img_req = True
            prompt_desc = user_message[len(kw):].strip()
            break

    if is_img_req and prompt_desc:
        enhanced_prompt_req = f"Translate the following description into a highly detailed English image generation prompt. Output ONLY the English prompt text, without any explanations, prefixes or introductions: {prompt_desc}"
        english_prompt = None
        
        # Try Gemini
        gemini_key = os.getenv('GEMINI_API_KEY', '').strip()
        if gemini_key and len(gemini_key) > 20:
            try:
                client = genai.Client(api_key=gemini_key)
                response = client.models.generate_content(
                    model='gemini-1.5-flash',
                    contents=enhanced_prompt_req,
                    config=types.GenerateContentConfig(max_output_tokens=150)
                )
                if response.text:
                    english_prompt = response.text.strip()
            except Exception:
                pass

        # Try OpenRouter
        if not english_prompt:
            api_key = os.getenv('AI_API_KEY') or os.getenv('GROQ_API_KEY')
            if api_key:
                api_key = api_key.replace('"', '').replace("'", "").strip()
                try:
                    response = requests.post(
                        url="https://openrouter.ai/api/v1/chat/completions",
                        headers={
                            "Authorization": f"Bearer {api_key}",
                            "Content-Type": "application/json",
                        },
                        data=json.dumps({"model": "deepseek/deepseek-chat", "messages": [{"role": "user", "content": enhanced_prompt_req}]}),
                        timeout=10
                    )
                    result = response.json()
                    if 'choices' in result:
                        english_prompt = result['choices'][0]['message']['content'].strip()
                except Exception:
                    pass

        if not english_prompt:
            english_prompt = prompt_desc

        import urllib.parse
        encoded_prompt = urllib.parse.quote(english_prompt)
        image_url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?width=1024&height=1024&nologo=true&private=true"
        
        ai_response = f"إليك الصورة التي قمت بتوليدها بناءً على طلبك:\n\n![{prompt_desc}]({image_url})"
        return finalize_chat_response(user_message, ai_response)

    
    # Priority 1: Direct Gemini (Fastest if key is valid)
    gemini_key = os.getenv('GEMINI_API_KEY', '').strip()
    if gemini_key and len(gemini_key) > 20:
        try:
            client = genai.Client(api_key=gemini_key)
            contents = []
            if user_message: contents.append(user_message)
            if image_data and "," in image_data:
                import base64
                header, encoded = image_data.split(",", 1)
                img_data = base64.b64decode(encoded)
                mime = header.split(";")[0].split(":")[1]
                contents.append(types.Part.from_bytes(data=img_data, mime_type=mime))
            
            response = client.models.generate_content(
                model='gemini-1.5-flash',
                contents=contents,
                config=types.GenerateContentConfig(max_output_tokens=1000)
            )
            if response.text:
                return finalize_chat_response(user_message, response.text)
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
                return finalize_chat_response(user_message, result['choices'][0]['message']['content'])
        except Exception as e:
            print(f"OpenRouter Error: {e}")

    return jsonify({'error': 'عذراً، جميع المحركات مشغولة حالياً. حاول ثانية.'}), 500

def finalize_chat_response(user_message, ai_response):
    # Save to DB
    chat_user = Chat(user_id=current_user.id, role='user', content=user_message)
    chat_ai = Chat(user_id=current_user.id, role='assistant', content=ai_response)
    
    if not current_user.is_premium:
        current_user.free_attempts -= 1
    
    db.session.add(chat_user)
    db.session.add(chat_ai)
    db.session.commit()

    return jsonify({'response': ai_response, 'remaining': current_user.free_attempts if not current_user.is_premium else '∞'})

@app.route('/api/remove-bg', methods=['POST'])
@login_required
def remove_bg():
    image_data = request.json.get('image')
    if not image_data:
        return jsonify({'error': 'No image provided'}), 400
    
    try:
        api_key = os.getenv('REMOVEBG_API_KEY')
        header, encoded = image_data.split(",", 1)
        import base64
        img_bytes = base64.b64decode(encoded)
        
        response = requests.post(
            'https://api.remove.bg/v1.0/removebg',
            files={'image_file': img_bytes},
            data={'size': 'auto'},
            headers={'X-Api-Key': api_key},
        )
        
        if response.status_code == requests.codes.ok:
            new_image_base64 = base64.b64encode(response.content).decode('utf-8')
            return jsonify({'image': f"data:image/png;base64,{new_image_base64}"})
        else:
            return jsonify({'error': f"Remove.bg Error: {response.text}"}), response.status_code
            
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/pricing')
def pricing():
    return render_template('pricing.html')

@app.route('/pay', methods=['GET', 'POST'])
@login_required
def pay():
    if request.method == 'POST':
        if 'proof' not in request.files:
            flash('يرجى رفع صورة إثبات الدفع', 'error')
            return redirect(request.url)
        file = request.files['proof']
        if file.filename == '':
            flash('لا يوجد ملف محدد', 'error')
            return redirect(request.url)
        
        filename = secure_filename(f"{current_user.id}_{datetime.now().timestamp()}_{file.filename}")
        file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
        
        new_transaction = Transaction(user_id=current_user.id, proof_image=filename)
        db.session.add(new_transaction)
        db.session.commit()
        
        flash('تم رفع الإثبات بنجاح. سيتم تفعيل حسابك بعد مراجعة المسؤول (خلال ساعة غالباً).', 'success')
        return redirect(url_for('chat_page'))
    return render_template('payment.html')

# --- Admin Routes ---
@app.route('/admin')
@login_required
def admin_panel():
    if not current_user.is_admin:
        return "غير مسموح", 403
    pending_txs = Transaction.query.filter_by(status='pending').order_by(Transaction.timestamp.desc()).all()
    approved_txs = Transaction.query.filter_by(status='approved').order_by(Transaction.timestamp.desc()).all()
    premium_users = User.query.filter_by(is_premium=True).all()
    return render_template(
        'admin.html', 
        transactions=pending_txs, 
        approved_transactions=approved_txs,
        premium_users=premium_users
    )

@app.route('/admin/approve/<int:tx_id>')
@login_required
def approve_payment(tx_id):
    if not current_user.is_admin:
        return "غير مسموح", 403
    tx = Transaction.query.get_or_404(tx_id)
    tx.status = 'approved'
    user = User.query.get(tx.user_id)
    user.is_premium = True
    user.premium_expiry = datetime.now() + timedelta(days=30)
    db.session.commit()
    flash(f'تم تفعيل اشتراك المستخدم {user.username}', 'success')
    return redirect(url_for('admin_panel'))

@app.route('/admin/reject/<int:tx_id>')
@login_required
def reject_payment(tx_id):
    if not current_user.is_admin:
        return "غير مسموح", 403
    tx = Transaction.query.get_or_404(tx_id)
    tx.status = 'rejected'
    db.session.commit()
    flash(f'تم رفض طلب التفعيل للمستخدم', 'info')
    return redirect(url_for('admin_panel'))

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)

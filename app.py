# This is an updated version of the Vinlab store application.
# Changes:
# - Switched from SQLite to PostgreSQL for the database.
# To run it:
# 1. Install required libraries: pip install flask flask-sqlalchemy reportlab qrcode[pil] psycopg2-binary
# 2. Set up PostgreSQL: Create a database, e.g., 'vinlab', and user with credentials.
# 3. Update the SQLALCHEMY_DATABASE_URI below with your Postgres credentials.
# 4. Save to app.py and run: python app.py
# 5. Access at http://127.0.0.1:5000/
# Yes, there is a web interface with HTML forms for interaction.

from flask import Flask, request, jsonify, render_template_string, send_file
from flask_sqlalchemy import SQLAlchemy
import io
import xml.etree.ElementTree as ET
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
import qrcode
from PIL import Image
import datetime
from flask import render_template, redirect, url_for, flash, abort
from sqlalchemy import func
import base64
import os
from werkzeug.utils import secure_filename
from sqlalchemy import text
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps
from flask import session


app = Flask(__name__)
# Update with your PostgreSQL credentials
# Example: 'postgresql://username:password@localhost/vinlab'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///vinlab.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SECRET_KEY'] = 'secret'
app.config['UPLOAD_FOLDER'] = os.path.join('static', 'uploads')
app.config['ADMIN_USER'] = 'admin'                 # имя пользователя
app.config['ADMIN_PASSWORD'] = 'your-dev-password'  # явный пароль (локально)
app.config['ADMIN_PASSWORD_HASH'] = generate_password_hash(app.config['ADMIN_PASSWORD'])

os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
ALLOWED_EXT = {'png','jpg','jpeg','gif'}
db = SQLAlchemy(app)

class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    brand = db.Column(db.String(100))
    category = db.Column(db.String(50))
    price = db.Column(db.Float, nullable=False, default=0.0)
    stock = db.Column(db.Integer, nullable=False, default=0)

    # new fields
    image_filename = db.Column(db.String(200), nullable=True)
    alcohol_strength = db.Column(db.Float, nullable=True)  # процент, например 12.5
    ingredients = db.Column(db.Text, nullable=True)
    nutrition = db.Column(db.Text, nullable=True)
    description = db.Column(db.Text, nullable=True)

class Reservation(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(100), nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    confirmed = db.Column(db.Boolean, default=False)
    reservation_code = db.Column(db.String(50), unique=True)

class B2BOrder(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    inn = db.Column(db.String(20), nullable=False)
    details = db.Column(db.Text, nullable=False)  # Company details
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    confirmed = db.Column(db.Boolean, default=False)

class Rating(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False)
    score = db.Column(db.Integer, nullable=False)  # 1..5
    created_at = db.Column(db.DateTime, default=datetime.datetime.utcnow)

class Comment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False)
    author = db.Column(db.String(100), nullable=True)
    text = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.datetime.utcnow)

# Create DB tables (run once or use migrations in production)
with app.app_context():
    db.create_all()

    # Автоматически добавляем недостающие колонки в таблицу product (SQLite поддерживает ADD COLUMN)
    # (безопасно — будет выполнено только если колонка не существует)
    def ensure_product_columns():
        conn = db.engine.connect()
        try:
            res = conn.execute(text("PRAGMA table_info('product')"))
            existing = {row['name'] for row in res.mappings()}
            alters = []
            if 'image_filename' not in existing:
                alters.append("ALTER TABLE product ADD COLUMN image_filename VARCHAR")
            if 'alcohol_strength' not in existing:
                alters.append("ALTER TABLE product ADD COLUMN alcohol_strength FLOAT")
            if 'ingredients' not in existing:
                alters.append("ALTER TABLE product ADD COLUMN ingredients TEXT")
            if 'nutrition' not in existing:
                alters.append("ALTER TABLE product ADD COLUMN nutrition TEXT")
            if 'description' not in existing:
                alters.append("ALTER TABLE product ADD COLUMN description TEXT")
            # Выполнить ALTERы по одному
            for sql in alters:
                try:
                    conn.execute(text(sql))
                    print("Applied:", sql)
                except Exception as e:
                    print("Failed to apply:", sql, ":", e)
        finally:
            conn.close()

    ensure_product_columns()

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get('is_admin'):
            return redirect(url_for('admin_login', next=request.path))
        return f(*args, **kwargs)
    return decorated

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.',1)[1].lower() in ALLOWED_EXT

# Helper functions (same as before)
def generate_qr_code(data):
    qr = qrcode.QRCode(version=1, box_size=10, border=5)
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill='black', back_color='white')
    img_byte_arr = io.BytesIO()
    img.save(img_byte_arr, format='PNG')
    img_byte_arr.seek(0)
    return img_byte_arr

def generate_pdf_report(title, data):
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)
    c.drawString(100, 750, title)
    y = 700
    for line in data:
        c.drawString(100, y, line)
        y -= 20
    c.save()
    buffer.seek(0)
    return buffer

def generate_xml_invoice(order_id, inn, details, product, quantity, price):
    root = ET.Element("Invoice")
    ET.SubElement(root, "OrderID").text = str(order_id)
    ET.SubElement(root, "INN").text = inn
    ET.SubElement(root, "Details").text = details
    ET.SubElement(root, "Product").text = product.name
    ET.SubElement(root, "Quantity").text = str(quantity)
    ET.SubElement(root, "TotalPrice").text = str(quantity * product.price)
    tree = ET.ElementTree(root)
    xml_byte_arr = io.BytesIO()
    tree.write(xml_byte_arr, encoding='utf-8', xml_declaration=True)
    xml_byte_arr.seek(0)
    return xml_byte_arr

# Routes

@app.route('/')
def home():
    products = Product.query.all()
    categories = [c[0] for c in db.session.query(Product.category).distinct().all() if c[0]]
    return render_template('base.html', products=products, categories=categories, now=datetime.datetime.now())

@app.route('/search', methods=['GET', 'POST'])
def search():
    if request.method == 'POST':
        query = (request.form.get('query') or '').strip()
        category = (request.form.get('category') or '').strip()
    else:
        query = (request.args.get('query') or '').strip()
        category = (request.args.get('category') or '').strip()

    q = Product.query
    if query:
        q = q.filter(
            (func.lower(Product.name).like(f'%{query.lower()}%')) |
            (func.lower(Product.brand).like(f'%{query.lower()}%'))
        )
    if category:
        q = q.filter(Product.category == category)

    products = q.all()
    categories = [c[0] for c in db.session.query(Product.category).distinct().all() if c[0]]
    return render_template('base.html',
                           products=products,
                           categories=categories,
                           now=datetime.datetime.now(),
                           search_query=query,
                           selected_category=category)


@app.route('/reserve', methods=['GET', 'POST'])
def reserve():
    # Список товаров для формы (GET и при ошибке POST)
    products = Product.query.order_by(Product.name).all()

    if request.method == 'POST':
        full_name = (request.form.get('full_name') or '').strip()
        phone = (request.form.get('phone') or '').strip()
        try:
            product_id = int(request.form.get('product_id'))
            quantity = int(request.form.get('quantity'))
        except (TypeError, ValueError):
            flash('Неправильный product_id или quantity', 'error')
            return render_template('reserve.html', products=products)

        product = Product.query.get(product_id)
        if not product or product.stock < quantity:
            flash('Товар недоступен в нужном количестве', 'error')
            return render_template('reserve.html', products=products)

        reservation = Reservation(
            full_name=full_name,
            phone=phone,
            product_id=product_id,
            quantity=quantity,
            confirmed=False
        )
        reservation.reservation_code = f"RES-{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}"
        db.session.add(reservation)
        db.session.commit()

        # Сгенерировать QR и закодировать в base64 для отображения inline
        qr_img = generate_qr_code(reservation.reservation_code)
        qr_bytes = qr_img.read()
        qr_b64 = base64.b64encode(qr_bytes).decode('ascii')
        qr_data_uri = f"data:image/png;base64,{qr_b64}"

        return render_template('reserve_result.html',
                               reservation=reservation,
                               product=product,
                               qr_data_uri=qr_data_uri,
                               now=datetime.datetime.now())

    # GET — показать форму
    return render_template('reserve.html', products=products, now=datetime.datetime.now())


@app.route('/b2b_invoice/<int:order_id>')
def b2b_invoice(order_id):
    order = B2BOrder.query.get_or_404(order_id)
    product = Product.query.get(order.product_id)
    xml_invoice = generate_xml_invoice(order.id, order.inn, order.details, product, order.quantity, product.price)
    return send_file(xml_invoice, mimetype='application/xml', as_attachment=True, download_name=f'invoice_{order.id}.xml')


@app.route('/b2b_order', methods=['GET', 'POST'])
def b2b_order():
    products = Product.query.order_by(Product.name).all()
    if request.method == 'POST':
        inn = (request.form.get('inn') or '').strip()
        details = (request.form.get('details') or '').strip()
        try:
            product_id = int(request.form.get('product_id'))
            quantity = int(request.form.get('quantity'))
        except (TypeError, ValueError):
            flash('Неправильные данные в форме', 'error')
            return render_template('b2b_order.html', products=products)

        product = Product.query.get(product_id)
        if not product or product.stock < quantity:
            flash('Товар недоступен', 'error')
            return render_template('b2b_order.html', products=products)

        order = B2BOrder(inn=inn, details=details, product_id=product_id, quantity=quantity)
        db.session.add(order)
        db.session.commit()

        # Показываем страницу подтверждения и даём ссылку для скачивания XML
        return render_template('b2b_result.html', order=order, product=product, now=datetime.datetime.now())

    return render_template('b2b_order.html', products=products, now=datetime.datetime.now())

from flask import request, render_template, redirect, url_for

@app.route('/admin/products', methods=['GET', 'POST'])
@admin_required
def manage_products():
    # Добавление товара
    if request.method == 'POST' and request.form.get('_method') != 'DELETE' and 'name' in request.form:
        try:
            name = request.form['name'].strip()
            brand = request.form.get('brand', '').strip()
            category = request.form.get('category', '').strip()
            price = float(request.form.get('price') or 0)
            stock = int(request.form.get('stock') or 0)
            alcohol_strength = request.form.get('alcohol_strength')
            alcohol_strength = float(alcohol_strength) if alcohol_strength else None
            ingredients = request.form.get('ingredients') or None
            nutrition = request.form.get('nutrition') or None
            description = request.form.get('description') or None

            image_filename = None
            if 'image' in request.files:
                f = request.files['image']
                if f and allowed_file(f.filename):
                    fname = secure_filename(f.filename)
                    path = os.path.join(app.config['UPLOAD_FOLDER'], fname)
                    f.save(path)
                    image_filename = fname

        except Exception as e:
            flash('Неверные данные для товара', 'error')
            return redirect(url_for('manage_products'))

        product = Product(name=name, brand=brand, category=category, price=price, stock=stock,
                          image_filename=image_filename, alcohol_strength=alcohol_strength,
                          ingredients=ingredients, nutrition=nutrition, description=description)
        db.session.add(product)
        db.session.commit()
        flash('Товар добавлен', 'success')
        return redirect(url_for('manage_products'))

    # Удаление товара (через POST + скрытое поле _method=DELETE)
    if request.method == 'POST' and request.form.get('_method') == 'DELETE':
        try:
            product_id = int(request.form['product_id'])
            product = Product.query.get(product_id)
            if product:
                db.session.delete(product)
                db.session.commit()
                flash('Товар удалён', 'success')
            else:
                flash('Товар не найден', 'error')
        except Exception:
            flash('Ошибка при удалении', 'error')
        return redirect(url_for('manage_products'))

    # GET — отображение
    products = Product.query.order_by(Product.id.desc()).all()
    product_map = {p.id: p for p in products}  # map id -> Product
    reservations = Reservation.query.order_by(Reservation.id.desc()).all()
    orders = B2BOrder.query.order_by(B2BOrder.id.desc()).all()

    return render_template('admin_products.html',
                           products=products,
                           reservations=reservations,
                           orders=orders,
                           product_map=product_map,
                           now=datetime.datetime.now())

@app.route('/product/<int:product_id>', methods=['GET', 'POST'])
def product_detail(product_id):
    p = Product.query.get_or_404(product_id)
    # получить комментарии и среднюю оценку (если добавили модели — см. пункт 7)
    avg_rating = None
    comments = []
    if 'Rating' in globals():
        avg_rating = db.session.query(func.avg(Rating.score)).filter(Rating.product_id==product_id).scalar()
        comments = Comment.query.filter_by(product_id=product_id).order_by(Comment.created_at.desc()).all()
    return render_template('product.html', product=p, avg_rating=avg_rating, comments=comments, now=datetime.datetime.now())


@app.route('/admin/confirm_reservation', methods=['POST'])
def confirm_reservation():
    reservation_id = int(request.form['reservation_id'])
    reservation = Reservation.query.get(reservation_id)
    if reservation and not reservation.confirmed:
        product = Product.query.get(reservation.product_id)
        if product and product.stock >= reservation.quantity:
            product.stock -= reservation.quantity
            reservation.confirmed = True
            db.session.commit()
            flash('Резервация подтверждена', 'success')
            return redirect(url_for('manage_products'))
        flash('Недостаточно товара на складе', 'error')
        return redirect(url_for('manage_products'))
    flash('Резервация не найдена или уже подтверждена', 'error')
    return redirect(url_for('manage_products'))


@app.route('/admin/confirm_b2b', methods=['POST'])
def confirm_b2b():
    order_id = int(request.form['order_id'])
    order = B2BOrder.query.get(order_id)
    if order and not order.confirmed:
        product = Product.query.get(order.product_id)
        if product and product.stock >= order.quantity:
            product.stock -= order.quantity
            order.confirmed = True
            db.session.commit()
            flash('B2B заказ подтверждён', 'success')
            return redirect(url_for('manage_products'))
        flash('Недостаточно товара', 'error')
        return redirect(url_for('manage_products'))
    flash('Заказ не найден или уже подтверждён', 'error')
    return redirect(url_for('manage_products'))

@app.route('/product/<int:product_id>/comment', methods=['POST'])
def product_comment(product_id):
    product = Product.query.get_or_404(product_id)
    try:
        score = int(request.form.get('score') or 0)
        text = (request.form.get('text') or '').strip()
        author = (request.form.get('author') or '').strip()
        if score and 1 <= score <= 5:
            r = Rating(product_id=product_id, score=score)
            db.session.add(r)
        if text:
            c = Comment(product_id=product_id, text=text, author=author or None)
            db.session.add(c)
        db.session.commit()
        flash('Спасибо за отзыв!', 'success')
    except Exception as e:
        flash('Не удалось отправить отзыв', 'error')
    return redirect(url_for('product_detail', product_id=product_id))

@app.route('/reports/reservations')
def report_reservations():
    reservations = Reservation.query.all()
    data = [f"ID: {r.id}, Name: {r.full_name}, Product ID: {r.product_id}, Qty: {r.quantity}, Confirmed: {r.confirmed}" for r in reservations]
    pdf = generate_pdf_report("Reservations Report", data)
    return send_file(pdf, mimetype='application/pdf', as_attachment=True, download_name='reservations.pdf')

@app.route('/reports/b2b_orders')
def report_b2b_orders():
    orders = B2BOrder.query.all()
    data = [f"ID: {o.id}, INN: {o.inn}, Product ID: {o.product_id}, Qty: {o.quantity}, Confirmed: {o.confirmed}" for o in orders]
    pdf = generate_pdf_report("B2B Orders Report", data)
    return send_file(pdf, mimetype='application/pdf', as_attachment=True, download_name='b2b_orders.pdf')

@app.route('/reports/stock')
def report_stock():
    products = Product.query.all()
    data = [f"ID: {p.id}, Name: {p.name}, Stock: {p.stock}" for p in products]
    pdf = generate_pdf_report("Stock Report", data)
    return send_file(pdf, mimetype='application/pdf', as_attachment=True, download_name='stock.pdf')

@app.route('/admin/login', methods=['GET','POST'])
def admin_login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')

        admin_user = app.config.get('ADMIN_USER', 'admin')
        pw_hash = app.config.get('ADMIN_PASSWORD_HASH')  # ожидается hash

        if username == admin_user and pw_hash and check_password_hash(pw_hash, password):
            session['is_admin'] = True
            flash('Вход выполнен', 'success')
            next_url = request.args.get('next') or url_for('manage_products')
            return redirect(next_url)

        flash('Неверный логин или пароль', 'error')
    return render_template('admin_login.html')


@app.route('/admin/logout')
def admin_logout():
    session.pop('is_admin', None)
    flash('Выход выполнен', 'success')
    return redirect(url_for('home'))


if __name__ == '__main__':
    app.run(debug=True)
import os, json, uuid, sys
from datetime import date, timedelta
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash
from werkzeug.security import generate_password_hash, check_password_hash

USE_AWS = os.getenv("USE_AWS", "0") == "1"      # 1 = DynamoDB + SNS, 0 = local JSON demo mode
REGION = os.getenv("AWS_REGION", "us-east-1")
USERS_T = os.getenv("USERS_TABLE", "MediStockUsers")
INV_T = os.getenv("INVENTORY_TABLE", "MediStockInventory")
TOPIC = os.getenv("SNS_TOPIC_ARN", "")

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "change-this-secret")

if USE_AWS:
    import boto3  # credentials come from the EC2 IAM role
    ddb = boto3.resource("dynamodb", region_name=REGION)
    users_tbl, inv_tbl = ddb.Table(USERS_T), ddb.Table(INV_T)
    sns = boto3.client("sns", region_name=REGION)

# ---------- storage layer ----------
DB = "data.json"
def _load():
    return json.load(open(DB)) if os.path.exists(DB) else {"users": {}, "items": {}}
def _save(d):
    json.dump(d, open(DB, "w"), indent=1)

def get_user(u):
    return users_tbl.get_item(Key={"username": u}).get("Item") if USE_AWS else _load()["users"].get(u)
def put_user(r):
    if USE_AWS: users_tbl.put_item(Item=r)
    else:
        d = _load(); d["users"][r["username"]] = r; _save(d)
def user_count():
    return users_tbl.scan(Select="COUNT")["Count"] if USE_AWS else len(_load()["users"])
def all_items():
    items = inv_tbl.scan()["Items"] if USE_AWS else list(_load()["items"].values())
    for i in items:
        i["quantity"], i["threshold"] = int(i["quantity"]), int(i["threshold"])
    return sorted(items, key=lambda i: i["name"].lower())
def get_item(iid):
    return next((i for i in all_items() if i["item_id"] == iid), None)
def put_item(r):
    if USE_AWS: inv_tbl.put_item(Item=r)
    else:
        d = _load(); d["items"][r["item_id"]] = r; _save(d)
def del_item(iid):
    if USE_AWS: inv_tbl.delete_item(Key={"item_id": iid})
    else:
        d = _load(); d["items"].pop(iid, None); _save(d)

# ---------- helpers ----------
def status(i):
    exp = date.fromisoformat(i["expiry"])
    if exp < date.today(): return "expired"
    if i["quantity"] < i["threshold"]: return "low"
    if exp <= date.today() + timedelta(days=30): return "expiring"
    return "ok"

def notify(i):
    msg = (f"LOW STOCK: {i['name']} (batch {i['batch']}) has {i['quantity']} units, "
           f"below threshold {i['threshold']}.")
    if USE_AWS and TOPIC:
        try:
            sns.publish(TopicArn=TOPIC, Subject="MediStock low stock alert", Message=msg)
            return "Low-stock email alert sent via SNS."
        except Exception as e:
            return f"SNS alert failed: {e}"
    return "Demo mode alert: " + msg

def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if "user" not in session:
            return redirect(url_for("login"))
        return f(*a, **k)
    return w

app.jinja_env.globals["status"] = status
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024
UPLOADS = os.path.join(app.root_path, "static", "uploads")
os.makedirs(UPLOADS, exist_ok=True)

def kind(n):
    n = n.lower()
    for w, k in (("inhaler", "inhaler"), ("syrup", "syrup"), ("gel", "tube"), ("cream", "tube"),
                 ("sachet", "sachet"), ("insulin", "vial"), ("injection", "vial"), ("vial", "vial")):
        if w in n: return k
    return "tablet"
app.jinja_env.globals["kind"] = kind
def default_img(n):
    for ext in ("jpg", "jpeg", "png", "webp"):
        fn = f"{kind(n)}.{ext}"
        if os.path.exists(os.path.join(app.root_path, "static", "meds", fn)):
            return fn
app.jinja_env.globals["default_img"] = default_img
LABELS = {"tablet": "Tablets", "syrup": "Syrup", "vial": "Injection", "tube": "Topical", "inhaler": "Inhaler", "sachet": "Sachet"}
app.jinja_env.globals["label"] = lambda n: LABELS[kind(n)]
def division(n):
    return {"tablet": "Tablets", "syrup": "Syrups", "vial": "Injections"}.get(kind(n), "Others")
import re
DOSE = re.compile(r"\s+(\d+(?:\.\d+)?\s?(?:mg|mcg|ml|g|iu|k))\b", re.I)
def pack(n):
    m = DOSE.search(n)
    dose = m.group(1).replace(" ", "") if m else ""
    words = DOSE.sub("", n, count=1).split()
    title = (words[0] if words else n)[:13]
    if not dose:
        dose = " ".join(words[1:])[:12] or LABELS[kind(n)]
    return title, dose
app.jinja_env.globals["pack"] = pack
DIVS = [("Tablets", "💊"), ("Syrups", "🧴"), ("Injections", "💉"), ("Others", "🩹")]
app.jinja_env.globals["hue"] = lambda n: sum(map(ord, n)) * 7 % 360

STOCK = [(("amoxicillin", "syrup"), "amoxicillin-syrup"), (("amoxicillin",), "amoxicillin"), (("amlodipine",), "amlodipine"),
         (("aspirin",), "aspirin"), (("atorvastatin",), "atorvastatin"), (("azithromycin",), "azithromycin"),
         (("ceftriaxone",), "ceftriaxone"), (("cetirizine",), "cetirizine"), (("ciprofloxacin",), "ciprofloxacin"),
         (("cough",), "cough-syrup"), (("ibuprofen",), "ibuprofen"), (("losartan",), "losartan"),
         (("metformin",), "metformin"), (("ors", "sachet"), "ors"), (("pantoprazole",), "pantoprazole"),
         (("paracetamol",), "paracetamol"), (("vitamin", "b12"), "vitamin-b12"), (("vitamin", "d3"), "vitamin-d3"),
         (("diclofenac",), "diclofenac"), (("insulin",), "insulin"), (("omeprazole",), "omeprazole"), (("salbutamol",), "salbutamol")]
def stock(n):
    n = n.lower()
    for ks, f in STOCK:
        if all(k in n for k in ks): return f"stock/{f}.jpg"
    return None
app.jinja_env.globals["stock"] = stock

def save_photo(r):
    f = request.files.get("photo")
    if f and f.filename:
        ext = f.filename.rsplit(".", 1)[-1].lower()
        if ext in ("jpg", "jpeg", "png", "webp"):
            fn = f"{r['item_id']}_{uuid.uuid4().hex[:6]}.{ext}"
            f.save(os.path.join(UPLOADS, fn))
            r["photo"] = fn
        else:
            flash("Photo must be jpg, png or webp.", "err")

# ---------- auth ----------
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        u, p = request.form["username"].strip().lower(), request.form["password"]
        if len(u) < 3 or len(p) < 6:
            flash("Username min 3 chars, password min 6 chars.", "err")
        elif get_user(u):
            flash("Username already exists.", "err")
        else:
            role = "admin" if user_count() == 0 else "staff"   # first user is admin
            put_user({"username": u, "password": generate_password_hash(p), "role": role})
            flash(f"Registered as {role}. Please log in.", "ok")
            return redirect(url_for("login"))
    return render_template("auth.html", mode="register")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = request.form["username"].strip().lower()
        user = get_user(u)
        if user and check_password_hash(user["password"], request.form["password"]):
            session["user"], session["role"] = u, user["role"]
            return redirect(url_for("dashboard"))
        flash("Invalid username or password.", "err")
    return render_template("auth.html", mode="login")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

# ---------- inventory ----------
@app.route("/")
@login_required
def dashboard():
    q = request.args.get("q", "").lower()
    sel = request.args.get("cat", "")
    allv = all_items()
    items = [i for i in allv if (q in i["name"].lower() or q in i["batch"].lower())
             and (not sel or division(i["name"]) == sel)]
    divs = [(d, ic, sum(division(i["name"]) == d for i in allv)) for d, ic in DIVS]
    stats = {"total": len(allv),
             "low": sum(status(i) == "low" for i in allv),
             "expiring": sum(status(i) == "expiring" for i in allv),
             "expired": sum(status(i) == "expired" for i in allv)}
    return render_template("dashboard.html", items=items, stats=stats, q=q, sel=sel, divs=divs)

def parse_form():
    try:
        r = {"name": request.form["name"].strip(), "batch": request.form["batch"].strip(),
             "quantity": int(request.form["quantity"]), "threshold": int(request.form["threshold"]),
             "expiry": request.form["expiry"]}
        date.fromisoformat(r["expiry"])
        if not r["name"] or r["quantity"] < 0 or r["threshold"] < 0: raise ValueError
        return r
    except (ValueError, KeyError):
        return None

@app.route("/add", methods=["GET", "POST"])
@login_required
def add():
    if request.method == "POST":
        r = parse_form()
        if not r:
            flash("Please fill all fields with valid values.", "err")
        else:
            r["item_id"] = uuid.uuid4().hex[:10]
            r["photo"] = ""
            save_photo(r)
            put_item(r)
            flash("Medicine added.", "ok")
            if r["quantity"] < r["threshold"]: flash(notify(r), "warn")
            return redirect(url_for("dashboard"))
    return render_template("form.html", item=None)

@app.route("/edit/<iid>", methods=["GET", "POST"])
@login_required
def edit(iid):
    item = get_item(iid)
    if not item: return redirect(url_for("dashboard"))
    if request.method == "POST":
        r = parse_form()
        if not r:
            flash("Please fill all fields with valid values.", "err")
        else:
            r["item_id"] = iid
            r["photo"] = item.get("photo", "")
            save_photo(r)
            put_item(r)
            flash("Medicine updated.", "ok")
            if r["quantity"] < r["threshold"]: flash(notify(r), "warn")
            return redirect(url_for("dashboard"))
    return render_template("form.html", item=item)

@app.route("/delete/<iid>", methods=["POST"])
@login_required
def delete(iid):
    if session.get("role") != "admin":
        flash("Only admins can delete records.", "err")
    else:
        del_item(iid); flash("Medicine deleted.", "ok")
    return redirect(url_for("dashboard"))

@app.route("/health")
def health():
    return {"status": "ok", "aws": USE_AWS}


# ---------- demo seed data (local mode only) ----------
def seed_demo():
    import random
    d = _load()
    if d["users"] or d["items"]:
        return
    random.seed(7)
    d["users"]["admin"] = {"username": "admin", "password": generate_password_hash("admin123"), "role": "admin"}
    d["users"]["staff"] = {"username": "staff", "password": generate_password_hash("staff123"), "role": "staff"}
    meds = ["Paracetamol 500mg", "Amoxicillin 250mg", "Ibuprofen 400mg", "Cetirizine 10mg", "Metformin 500mg",
            "Azithromycin 500mg", "Omeprazole 20mg", "Atorvastatin 10mg", "Amlodipine 5mg", "Insulin Glargine",
            "Salbutamol Inhaler", "Diclofenac Gel", "ORS Sachets", "Pantoprazole 40mg", "Vitamin D3 60K",
            "Ciprofloxacin 500mg", "Aspirin 75mg", "Losartan 50mg", "Cough Syrup 100ml",
            "Amoxicillin Syrup", "Ceftriaxone Vial", "Vitamin B12 Injection"]
    for n in meds:
        iid = uuid.uuid4().hex[:10]
        th = random.choice([20, 30, 50, 100])
        qty = random.choice([random.randint(3, th - 1), random.randint(th, th * 5)])
        exp = date.today() + timedelta(days=random.choice([-20, 12, 25, 90, 180, 365, 540, 700]))
        d["items"][iid] = {"item_id": iid, "name": n, "batch": f"B{random.randint(1000, 9999)}",
                           "quantity": qty, "threshold": th, "expiry": exp.isoformat()}
    _save(d)

if not USE_AWS:
    seed_demo()

# ---------- one-time AWS setup: python app.py init-aws ----------
def init_aws():
    import boto3
    c = boto3.client("dynamodb", region_name=REGION)
    for name, key in ((USERS_T, "username"), (INV_T, "item_id")):
        try:
            c.create_table(TableName=name, BillingMode="PAY_PER_REQUEST",
                           KeySchema=[{"AttributeName": key, "KeyType": "HASH"}],
                           AttributeDefinitions=[{"AttributeName": key, "AttributeType": "S"}])
            print("Created table", name)
        except c.exceptions.ResourceInUseException:
            print("Table exists:", name)
    arn = boto3.client("sns", region_name=REGION).create_topic(Name="MediStockAlerts")["TopicArn"]
    print("SNS topic ARN (set as SNS_TOPIC_ARN, then subscribe your email in the SNS console):", arn)

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "init-aws":
        init_aws()
    else:
        app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=not USE_AWS)

from flask import Flask, request, jsonify
from functools import wraps
from models import db, User, APIKey
from config import Config
import jwt
import secrets
from datetime import datetime, timedelta
from werkzeug.security import generate_password_hash, check_password_hash
import hashlib
app = Flask(__name__)
app.config.from_object(Config)
db.init_app(app)

with app.app_context():
    db.create_all()
def require_user_auth(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        token = None
        auth_header = request.headers.get('Authorization')
        
        if auth_header and auth_header.startswith('Bearer '):
            token = auth_header.split(' ')[1]
        
        if not token:
            return jsonify({'error': 'Token required'}), 401
        
        try:
            payload = jwt.decode(token, app.config['SECRET_KEY'], algorithms=['HS256'])
            current_user = User.query.get(payload['user_id'])
            
            if not current_user:
                return jsonify({'error': 'Invalid token'}), 401
                
        except jwt.ExpiredSignatureError:
            return jsonify({'error': 'Token expired'}), 401
        except jwt.InvalidTokenError:
            return jsonify({'error': 'Invalid token'}), 401
        
        return f(current_user, *args, **kwargs)
    
    return decorated_function

# Authentication Routes
@app.route('/auth/signup', methods=['POST'])
def signup():
    data = request.get_json()
    
    if not data or not data.get('email') or not data.get('password'):
        return jsonify({'error': 'Email and password required'}), 400
    
    if User.query.filter_by(email=data['email']).first():
        return jsonify({'error': 'User already exists'}), 409
    
    hashed_password = generate_password_hash(data['password'])
    user = User(email=data['email'], password_hash=hashed_password)
    
    db.session.add(user)
    db.session.commit()
    
    return jsonify({'message': 'User created successfully', 'user_id': user.id}), 201

@app.route('/auth/login', methods=['POST'])
def login():
    data = request.get_json()
    
    if not data or not data.get('email') or not data.get('password'):
        return jsonify({'error': 'Email and password required'}), 400
    
    user = User.query.filter_by(email=data['email']).first()
    
    if not user or not check_password_hash(user.password_hash, data['password']):
        return jsonify({'error': 'Invalid credentials'}), 401
    
    token = jwt.encode({
        'user_id': user.id,
        'exp': datetime.utcnow() + timedelta(hours=24)
    }, app.config['SECRET_KEY'], algorithm='HS256')
    
    return jsonify({'token': token, 'user_id': user.id}), 200

# API Key Routes
@app.route('/keys/create', methods=['POST'])
@require_user_auth
def create_api_key(current_user):
    data = request.get_json() or {}
    existing_count = APIKey.query.filter_by(user_id=current_user.id).count()

    if existing_count >= 5:
        return jsonify({
            'error': 'API key limit reached (max 5 keys per user)'
        }), 400

    key = secrets.token_urlsafe(32)
    hashed_key = hashlib.sha256(key.encode()).hexdigest()
    expires_in_days = data.get('expires_in_days', data.get('expires_in', 30))
    
    api_key = APIKey(
        key=hashed_key,
        user_id=current_user.id,
        name=data.get('name', 'Unnamed Key'),
        expires_at=datetime.utcnow() + timedelta(days=expires_in_days)
    )
    
    db.session.add(api_key)
    db.session.commit()
    
    return jsonify({
        'api_key': key,
        'key_id': api_key.id,
        'expires_at': api_key.expires_at.isoformat()
    }), 201

@app.route('/keys/revoke/<int:key_id>', methods=['DELETE'])
@require_user_auth
def revoke_api_key(current_user, key_id):
    api_key = APIKey.query.filter_by(id=key_id, user_id=current_user.id).first()
    
    if not api_key:
        return jsonify({'error': 'API key not found'}), 404
    
    api_key.revoked = True
    db.session.commit()
    
    return jsonify({'message': 'API key revoked successfully'}), 200


@app.route('/keys/delete/<int:key_id>', methods=['DELETE'])
@require_user_auth
def delete_api_key(current_user, key_id):
    api_key = APIKey.query.filter_by(id=key_id, user_id=current_user.id).first()
    
    if not api_key:
        return jsonify({'error': 'API key not found'}), 404
    
    db.session.delete(api_key)
    db.session.commit()
    
    return jsonify({'message': 'API key deleted successfully'}), 200

@app.route('/keys/list', methods=['GET'])
@require_user_auth
def list_api_keys(current_user):
    keys = APIKey.query.filter_by(user_id=current_user.id).all()
    
    return jsonify({
        'keys': [{
            'id': key.id,
            'name': key.name,
            'created_at': key.created_at.isoformat(),
            'expires_at': key.expires_at.isoformat(),
            'revoked': key.revoked
        } for key in keys]
    }), 200

# Middleware Functions

def require_api_key(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        api_key = request.headers.get('X-API-Key')
        
        if not api_key:
            return jsonify({'error': 'API key required'}), 401
        
        # key = APIKey.query.filter_by(key=api_key).first()
        incoming_hash = hashlib.sha256(api_key.encode()).hexdigest()
        key = APIKey.query.filter_by(key=incoming_hash).first()
        if not key:
            return jsonify({'error': 'Invalid API key'}), 401
        
        if key.revoked:
            return jsonify({'error': 'API key revoked'}), 401
        
        if key.expires_at < datetime.utcnow():
            return jsonify({'error': 'API key expired'}), 401
        
        return f(key, *args, **kwargs)
    
    return decorated_function

def require_auth(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        auth_header = request.headers.get('Authorization')
        api_key_header = request.headers.get('X-API-Key')
        
        # Try JWT first
        if auth_header and auth_header.startswith('Bearer '):
            token = auth_header.split(' ')[1]
            try:
                payload = jwt.decode(token, app.config['SECRET_KEY'], algorithms=['HS256'])
                current_user = User.query.get(payload['user_id'])
                if current_user:
                    return f(auth_type='user', auth_data=current_user, *args, **kwargs)
            except:
                pass
        
        # Try API key
        if api_key_header:
            key = APIKey.query.filter_by(key=api_key_header).first()
            if key and not key.revoked and key.expires_at > datetime.utcnow():
                return f(auth_type='service', auth_data=key, *args, **kwargs)
        
        return jsonify({'error': 'Authentication required'}), 401
    
    return decorated_function

# Protected Routes Examples
@app.route('/api/user-only', methods=['GET'])
@require_user_auth
def user_only_route(current_user):
    return jsonify({
        'message': 'User authenticated',
        'user_id': current_user.id,
        'email': current_user.email
    }), 200

@app.route('/api/service-only', methods=['GET'])
@require_api_key
def service_only_route(api_key):
    return jsonify({
        'message': 'Service authenticated',
        'key_name': api_key.name,
        'user_id': api_key.user_id
    }), 200

@app.route('/api/protected', methods=['GET'])
@require_auth
def protected_route(auth_type, auth_data):
    if auth_type == 'user':
        return jsonify({
            'message': 'Accessed via user token',
            'user_id': auth_data.id,
            'email': auth_data.email
        }), 200
    else:
        return jsonify({
            'message': 'Accessed via API key',
            'key_name': auth_data.name,
            'user_id': auth_data.user_id
        }), 200

if __name__ == '__main__':
    app.run(debug=True)

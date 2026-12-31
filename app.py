import logging
from pathlib import Path
from flask import Flask, request
from werkzeug.exceptions import HTTPException

import auth
import files
import messages
import spaces
from db import close_db, initialize


def create_app(config=None):
    app = Flask(__name__)
    root = Path(app.root_path)
    app.config.update(DATABASE=root / 'chat.db', UPLOADS=root / 'uploads',
                      MAX_CONTENT_LENGTH=20 * 1024**2)
    app.config.update(config or {})
    app.logger.setLevel(logging.WARNING)
    logging.getLogger('werkzeug').setLevel(logging.WARNING)
    Path(app.config['UPLOADS']).mkdir(exist_ok=True)
    app.teardown_appcontext(close_db)
    with app.app_context():
        initialize()

    for module in (auth, messages, files, spaces):
        app.register_blueprint(module.bp, url_prefix='/api')

    @app.get('/')
    @app.get('/index.html')
    def index():
        return app.send_static_file('index.html')

    @app.get('/chat.html')
    def chat():
        return app.send_static_file('chat.html')

    @app.errorhandler(HTTPException)
    def error(exc):
        detail = '请求超过 20 MiB 上限' if exc.code == 413 else exc.description
        return {'error': detail}, exc.code

    @app.after_request
    def headers(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Content-Security-Policy'] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        if request.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    return app


if __name__ == '__main__':
    create_app().run(host='0.0.0.0', port=5000)

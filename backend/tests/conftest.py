"""Point the app at a throw-away database BEFORE any app module is imported."""
import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="tickerscope-tests-")
os.environ.update({
    "DATABASE_URL": f"sqlite:///{_tmp.replace(os.sep, '/')}/test.db",
    "MODEL_PATH": f"{_tmp}/models/",
    "DATA_PATH": f"{_tmp}/data/",
    "LOG_FILE": f"{_tmp}/logs/app.log",
    "FINSIGHT_OUTBOX_DIR": f"{_tmp}/outbox",
    "ENVIRONMENT": "development",
    "REQUIRE_AUTH": "0",
    "SECRET_KEY": "unit-test-key-0123456789abcdef0123456789",
    "GOOGLE_CLIENT_ID": "our-app",
    "BCRYPT_LOG_ROUNDS": "4",
    "RESEND_API_KEY": "",      # never send real mail from tests
    "MONGODB_URI": "",
    "MONGO_URI": "",
})

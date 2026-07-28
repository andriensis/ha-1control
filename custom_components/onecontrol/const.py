DOMAIN = "onecontrol"


# 1Control's Firebase Web API key, reverse-engineered from the official mobile app.
# Not a secret — scoped to user-level auth only (sign in/sign up/token refresh).
# No admin, Firestore, FCM, or broad Google API access. Safe to store in source.
FIREBASE_API_KEY = "AIzaSyAfwZUW5HAbDmA1KJxA4-6n3yeq2eBH5KA"
FIREBASE_AUTH_URL = (
    "https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword"
)
FIREBASE_REFRESH_URL = "https://securetoken.googleapis.com/v1/token"

# 1Control's Cloud Endpoints API key, reverse-engineered from the official mobile app.
# Required as ?key= on every backend request. Without a valid Firebase Bearer token
# the backend returns 401, so this key alone grants no data access. Safe to store in source.
BACKEND_API_KEY = "AIzaSyDt90BzaVvT167H7t2o7QXZHnAjb-EClGw"

# Backend base URLs. app1Control/v1 is the API the mobile app uses; a normal
# end-user account's own devices live there. webAdmin/v1 backs the web dashboard
# and only lists devices for manager/installer accounts (or Solos explicitly
# added to a web account). The client tries the app API first and falls back to
# webAdmin, so both account types work without any extra web setup.
API_BASE_URL = "https://onecontrolcloud.appspot.com/_ah/api/app1Control/v1"
API_BASE_URL_FALLBACK = "https://onecontrolcloud.appspot.com/_ah/api/webAdmin/v1"

CONF_DEVICES = "devices"
CONF_DORY_DEVICES = "dory_devices"
CONF_UID = "uid"
CONF_AUTO_CLOSE_DELAY = "auto_close_delay"
CONF_PIN = "pin"
CONF_DORY_UPDATE_INTERVAL = "dory_update_interval"

# Seconds before HA marks the gate as closed again after an open command.
# RF gates auto-close on their own; this keeps HA state in sync.
AUTO_CLOSE_DELAY = 10

# Dory state polling. Default 60s; users can tune, but never below
# DORY_UPDATE_INTERVAL_MIN — the 1Control cloud is shared infrastructure
# and aggressive polling risks throttling for everyone.
DORY_UPDATE_INTERVAL = 60
DORY_UPDATE_INTERVAL_MIN = 30
DORY_UPDATE_INTERVAL_MAX = 600

# Dory battery is 2× CR2032 in series. Raw API value is the cell-pair voltage
# in millivolts. CR2032 nominal is 3.0V (so 6000 mV fresh) and the discharge
# curve stays flat until roughly 2.5V/cell (5000 mV total) where it falls off a cliff.
DORY_BATTERY_HIGH_MV = 5700
DORY_BATTERY_MEDIUM_MV = 5300

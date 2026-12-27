"""Read-only NOEL portal to Home Assistant MQTT, with no control entities."""
from __future__ import annotations
import hashlib
import ipaddress
import json
import logging
import os
import re
import signal
import threading
import time
from urllib.parse import urlsplit, urljoin
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

HOST = "noel.mybero.com"
BASE = f"https://{HOST}/"
LOG = logging.getLogger("noel")
STOP = threading.Event()
VALUE = re.compile(r"^\s*([+-]?\d+(?:[.,]\d+)?)\s*(°C|%)\s*$")

# Portal register IDs and labels seen on the schematic; only read numeric fields.
BASE_FIELDS = {
    "buffer_top": ("0|temp_tank_hi", "Temperatura bufora góra", "°C", "temperature"),
    "buffer_middle": ("0|temp_tank_mid", "Temperatura bufora środek", "°C", "temperature"),
    "buffer_bottom": ("0|temp_tank_low", "Temperatura bufora dół", "°C", "temperature"),
    "outside": ("0|tzew_act", "Temperatura zewnętrzna", "°C", "temperature"),
    "co1_supply": ("0|temp_co1", "Temperatura zasilania CO1", "°C", "temperature"),
    "co2_supply": ("0|temp_co2", "Temperatura zasilania CO2", "°C", "temperature"),
    "co1_target": ("0|ob1_pok_pre", "Temperatura zadana pokoju CO1", "°C", "temperature"),
    "co2_target": ("0|ob2_pok_pre", "Temperatura zadana pokoju CO2", "°C", "temperature"),
    "co1_valve": ("0|ob1_zaw4d_pos", "Pozycja zaworu CO1", "%", None),
    "co2_valve": ("0|ob2_zaw4d_pos", "Pozycja zaworu CO2", "%", None),
}
REQUIRED = ("buffer_top", "buffer_middle", "buffer_bottom")
class ReadError(Exception): pass
class AuthError(ReadError): pass

def sensor_fields(room1=85, room2=86):
    if room1 == room2:
        raise ValueError("Identyfikatory czujników pokojowych muszą się różnić")
    return {
        **BASE_FIELDS,
        "room1_temp": (f"{room1}|temp", "Temperatura pokojowa CO1", "°C", "temperature"),
        "room1_humidity": (f"{room1}|rh", "Wilgotność pokojowa CO1", "%", "humidity"),
        "room2_temp": (f"{room2}|temp", "Temperatura pokojowa CO2", "°C", "temperature"),
        "room2_humidity": (f"{room2}|rh", "Wilgotność pokojowa CO2", "%", "humidity"),
    }

def parse_value(text, unit):
    m = VALUE.fullmatch(text or "")
    if not m or m.group(2) != unit:
        return None
    v = float(m.group(1).replace(",", "."))
    lo, hi = (-50.0, 130.0) if unit == "°C" else (0.0, 100.0)
    return v if lo <= v <= hi else None

def parse_reading(raw, fields):
    values = {key: parse_value(raw.get(reg), unit) for key,(reg,name,unit,dc) in fields.items()}
    if any(values[key] is None for key in REQUIRED):
        raise ReadError("Brak wartości w rejestrach: "+", ".join(key for key in REQUIRED if values[key] is None))
    return values

def device_key(label: str) -> str:
    match = re.search(r"\(\s*(\d+)\s*\)\s*$", label or "")
    if not match:
        raise ReadError("Nie można rozpoznać wybranego zbiornika")
    return match.group(1)

def allowed_url(value):
    url = urlsplit(value)
    return (url.scheme == "https" and url.hostname == HOST and
            url.username is None and url.password is None and url.port in (None, 443))

def supervisor_mqtt():
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        raise ReadError("Brak dostępu do usługi MQTT Supervisor")
    req = Request("http://supervisor/services/mqtt", headers={"Authorization": "Bearer " + token})
    try:
        with urlopen(req, timeout=10) as r:
            result = json.load(r)
    except HTTPError as exc:
        raise ReadError(f"Supervisor MQTT: HTTP {exc.code}. W razie braku rejestracji ustaw mqtt_host, mqtt_username i mqtt_password.") from None
    except (URLError, TimeoutError, ValueError):
        raise ReadError("Supervisor MQTT: brak odpowiedzi lub nieprawidłowy format.") from None
    data = result.get("data", result)
    if not isinstance(data, dict) or not data.get("host") or not data.get("port"):
        raise ReadError("Brak usługi MQTT. Uruchom Mosquitto broker.")
    return data

def mqtt_settings(options):
    """Use Supervisor service unless an explicitly configured local broker is selected."""
    host = str(options.get("mqtt_host") or "").strip()
    if not host:
        return supervisor_mqtt()
    # Do not silently use an unrelated or public broker with home telemetry.
    try:
        addr = ipaddress.ip_address(host)
        if not (addr.is_private or addr.is_loopback):
            raise ReadError("MQTT: adres musi należeć do sieci lokalnej.")
    except ValueError:
        if not re.fullmatch(r"[a-zA-Z0-9-]+(?:\.local)?", host):
            raise ReadError("MQTT: wpisz nazwę lokalną brokera lub prywatny adres IP, bez http://.")
    username = str(options.get("mqtt_username") or "")
    password = str(options.get("mqtt_password") or "")
    if not username or not password:
        raise ReadError("MQTT: przy ręcznym połączeniu wpisz login i hasło brokera.")
    port = int(options.get("mqtt_port",1883))
    if not 1 <= port <= 65535:
        raise ReadError("MQTT: nieprawidłowy port.")
    LOG.info("MQTT: korzystam z ręcznie skonfigurowanego brokera lokalnego.")
    return {"host":host,"port":port,"username":username,"password":password,
            "ssl":bool(options.get("mqtt_tls",False))}

def discovery_config(node, key, field, poll):
    _reg, name, unit, device_class = field
    base = f"noel_buffer/{node}"
    value = {
        "name": name, "unique_id": f"{node}_{key}",
        "state_topic": f"{base}/{key}/state",
        "availability_topic": f"{base}/availability",
        "payload_available":"online", "payload_not_available":"offline",
        "unit_of_measurement": unit,
        "state_class": "measurement", "expire_after": max(180, poll*3),
        "device": {"identifiers":[node], "name":"NOEL Bufor", "manufacturer":"NOEL",
                   "model":"Sterownik E-NOEL", "configuration_url":BASE},
    }
    if device_class:
        value["device_class"]=device_class
    return value

class Portal:
    def __init__(self, browser, options, fields):
        self.opts=options
        self.fields=fields
        self.device=None
        self.last_login=0.0
        self.context=browser.new_context(ignore_https_errors=False,accept_downloads=False,service_workers="block",
                                         viewport={"width":1440,"height":900}, locale="pl-PL")
        # No cross-origin browser requests. Same-origin portal resources and login only from visible UI.
        self.context.route("**/*", lambda route: route.continue_() if allowed_url(route.request.url) else route.abort())

    def close(self):
        self.context.close()

    def authenticate(self, page):
        if time.monotonic()-self.last_login < 600 and self.last_login:
            raise AuthError("Ponowne logowanie zbyt szybkie; sprawdź konto.")
        self.last_login=time.monotonic()
        form=page.locator("form.form-signin")
        form.wait_for(state="visible",timeout=12000)
        action=form.get_attribute("action")
        if not action or urljoin(page.url,action) != BASE+"login":
            raise AuthError("Nieoczekiwany formularz logowania; przerwano.")
        form.locator("#login").fill(self.opts["noel_login"])
        form.locator("#password").fill(self.opts["noel_password"])
        LOG.info("NOEL: otwarto formularz, wysyłam jedno żądanie logowania.")
        form.locator("button[name=do_login]").click()
        # Do not attempt another password if the login fails.
        try:
            page.locator("#selected_dev").wait_for(state="visible",timeout=45000)
        except Exception:
            if form.is_visible():
                raise AuthError("Po próbie nadal widoczny formularz logowania; sprawdź login/hasło.") from None
            raise AuthError("Portal nie udostępnił panelu w ciągu 45 sekund; sprawdź dostęp obserwatora.") from None
        if not allowed_url(page.url):
            raise AuthError("Nieoczekiwane przekierowanie po logowaniu.")
        LOG.info("NOEL: logowanie potwierdzone.")

    def read(self):
        page=self.context.new_page()
        page.set_default_timeout(18000)
        stage="nawigacja"
        try:
            response=page.goto(BASE,wait_until="domcontentloaded",timeout=25000)
            if response and response.status >= 400:
                raise ReadError(f"Portal zwrócił HTTP {response.status}")
            if not allowed_url(page.url):
                raise ReadError("Nieoczekiwany adres portalu")
            stage="oczekiwanie na login lub panel"
            page.locator("form.form-signin, #selected_dev").first.wait_for(state="visible",timeout=35000)
            if page.locator("form.form-signin").is_visible():
                stage="logowanie"
                self.authenticate(page)
            # Guard against the portal selecting another device after login.
            stage="wybór zbiornika"
            selected=page.locator("#selected_dev")
            selected.wait_for(state="visible",timeout=18000)
            did=device_key(selected.inner_text())
            expected=str(self.opts.get("device_id") or self.device or "")
            if expected and did != expected:
                raise ReadError("Wybrano inny zbiornik; sprawdź konfigurację.")
            self.device=did
            LOG.info("NOEL: rozpoznano wybrany zbiornik; oczekuję na czujniki.")
            # The dashboard is populated asynchronously; do not treat absent values as zero.
            all_ids=[f[0] for f in self.fields.values()]
            required=[self.fields[key][0] for key in REQUIRED]
            stage="pobieranie czujników"
            page.wait_for_function(
                """ids=>ids.every(id=>{const el=document.getElementById(id);
                return el && el.getClientRects().length && /[+-]?\\d+(?:[.,]\\d+)?\\s*°C/.test(el.innerText);})""",
                arg=required,timeout=45000)
            raw=page.evaluate(
                """ids=>Object.fromEntries(ids.map(id=>{const el=document.getElementById(id);
                return [id,el&&el.getClientRects().length?el.innerText:null]}))""",
                all_ids)
            values=parse_reading(raw,self.fields)
            LOG.info("NOEL: odczytano %s/%s sensorów.",sum(v is not None for v in values.values()),len(self.fields))
            return did,values
        except ReadError:
            raise
        except Exception as exc:
            # Never log exception message (may include credential fields or private URL).
            raise ReadError(f"NOEL: etap {stage}; błąd {type(exc).__name__}.") from None
        finally:
            page.close()

class Publisher:
    def __init__(self, settings, node, fields, poll):
        import paho.mqtt.client as mqtt
        self.node=node
        self.fields=fields
        self.poll=poll
        self.base=f"noel_buffer/{node}"
        self.client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id=node)
        if settings.get("username"):
            self.client.username_pw_set(settings["username"],settings.get("password"))
        if settings.get("ssl"):
            self.client.tls_set()
        self.connected=threading.Event()
        def on_connect(c,u,f,r,p):
            if not r.is_failure:
                self.connected.set()
            else:
                self.connected.clear()
                LOG.warning("MQTT: broker odmówił połączenia (kod %s).",r.value)
        self.client.on_connect=on_connect
        self.client.on_disconnect=lambda c,u,f,r,p: self.connected.clear()
        self.client.will_set(f"{self.base}/availability","offline",qos=1,retain=True)
        self.client.connect(settings["host"],int(settings["port"]),keepalive=30)
        self.client.loop_start()
        if not self.connected.wait(15):
            self.close()
            raise ReadError("Nie udało się połączyć z brokerem MQTT")
        self.offline()

    def publish(self, topic, payload, retain=True):
        if not self.connected.is_set():
            raise ReadError("Broker MQTT niedostępny")
        result=self.client.publish(topic,payload,qos=1,retain=retain)
        result.wait_for_publish(timeout=8)
        if not result.is_published():
            raise ReadError("Broker nie potwierdził zapisu")

    def refresh(self, values):
        for key,field in self.fields.items():
            self.publish(f"homeassistant/sensor/{self.node}_{key}/config",json.dumps(discovery_config(self.node,key,field,self.poll)))
            value=values.get(key)
            self.publish(f"{self.base}/{key}/state","None" if value is None else str(value),retain=False)
        self.publish(f"{self.base}/availability","online")

    def offline(self):
        try:
            self.publish(f"{self.base}/availability","offline")
        except Exception:
            pass

    def close(self):
        self.offline()
        self.client.disconnect()
        self.client.loop_stop()

def run():
    from playwright.sync_api import sync_playwright
    with open("/data/options.json",encoding="utf-8") as f:
        opts=json.load(f)
    if not opts.get("noel_login") or not opts.get("noel_password"):
        LOG.error("Wpisz login i hasło konta obserwatora w konfiguracji aplikacji.")
        return
    poll=max(60,min(900,int(opts.get("poll_seconds",120))))
    fields=sensor_fields(int(opts.get("room1_register",85)),int(opts.get("room2_register",86)))
    pub=None
    LOG.info("NOEL Bridge 0.1.2: start odczytu, interwał %s s.",poll)
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        portal=Portal(browser,opts,fields)
        try:
            while not STOP.is_set():
                stage="portal NOEL"
                try:
                    did,values=portal.read()
                    node="noel_"+hashlib.sha256(did.encode()).hexdigest()[:16]
                    if pub is None:
                        stage="konfiguracja MQTT"
                        settings=mqtt_settings(opts)
                        LOG.info("MQTT: adres i dane dostępne.")
                        stage="połączenie z brokerem"
                        pub=Publisher(settings,node,fields,poll)
                        LOG.info("MQTT: połączenie potwierdzone.")
                    stage="publikowanie sensorów MQTT"
                    pub.refresh(values)
                    LOG.info("Odczyt potwierdzony: %s/%s wartości. Czas odczytu portalu, nie czas próbki urządzenia.",
                             sum(v is not None for v in values.values()),len(fields))
                except AuthError as exc:
                    if pub: pub.offline()
                    LOG.error("NOEL: %s Uruchom ponownie po sprawdzeniu konta (bez kolejnej próby hasła).",exc)
                    STOP.wait()
                    break
                except ReadError as exc:
                    if pub: pub.offline()
                    LOG.warning("%s: %s; ponowienie za %s s.",stage,exc,poll)
                except Exception as exc:
                    if pub: pub.offline()
                    LOG.warning("Etap %s: błąd %s; ponowienie za %s s.",stage,type(exc).__name__,poll)
                STOP.wait(poll)
        finally:
            if pub: pub.close()
            portal.close()
            browser.close()

if __name__=="__main__":
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    signal.signal(signal.SIGTERM,lambda *_: STOP.set())
    signal.signal(signal.SIGINT,lambda *_: STOP.set())
    try:
        run()
    except Exception:
        LOG.error("Nie udało się uruchomić aplikacji. Sprawdź konfigurację, broker i architekturę.")
        raise SystemExit(1) from None

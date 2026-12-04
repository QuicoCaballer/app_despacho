# Conectar Gmail a la app del despacho

Hay que hacerlo una sola vez, con la cuenta de Google del desarrollador (la tuya).
Los nombres de los menús de Google Cloud cambian de vez en cuando; si alguno no coincide, busca el equivalente.

## 1. Proyecto y API de Gmail

1. Entra en https://console.cloud.google.com y crea un proyecto (por ejemplo, "app-despacho").
2. En "APIs y servicios" → "Biblioteca", busca **Gmail API** y pulsa **Habilitar**.

## 2. Pantalla de consentimiento (Google Auth Platform)

1. **Branding:** nombre de la app, correo de asistencia y correo de contacto.
2. **Audience (Público):** tipo **External** (para cuentas @gmail.com). Déjala en estado **Testing**.
3. En **Test users**, añade el Gmail de **cada persona** que vaya a conectar el suyo (máximo 100).
4. **Data access (Acceso a los datos):** añade estos dos permisos:
   - `https://www.googleapis.com/auth/gmail.readonly`
   - `https://www.googleapis.com/auth/gmail.send`

## 3. Credenciales

1. **Clients** → **Create client** → tipo **Web application**.
2. En **Authorized redirect URIs** pon exactamente:
   `http://127.0.0.1:8000/correo/oauth/callback/`
3. Guarda y copia el **Client ID** y el **Client secret**.

## 4. Archivo `.env`

Genera la clave con la que se cifrarán los tokens en la base de datos:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Añade al `.env` (sin comillas):

```
GOOGLE_CLIENT_ID=...
GOOGLE_CLIENT_SECRET=...
GMAIL_ENCRYPTION_KEY=...la clave generada...
```

- Guarda una copia de `GMAIL_ENCRYPTION_KEY`. Si se pierde o se cambia, nadie podrá usar su conexión y todos tendrán que reconectar.
- `.env` ya está en `.gitignore`: no lo subas nunca a GitHub.
- `docker-compose.yml` pasa todo el `.env` al contenedor de Postgres, así que estas variables también llegarán ahí. Es inofensivo en local, pero conviene separar los ajustes de la base de datos en otro archivo antes de desplegar.

## 5. Instalar y arrancar

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

Abre la app como **http://127.0.0.1:8000** (no `localhost`): la dirección tiene que coincidir con la registrada en Google.

## 6. Conectar

Pestaña **Correo** → **Conectar con Google**. Como la app no está verificada, Google mostrará el aviso
"Google no ha verificado esta aplicación": pulsa **Configuración avanzada** → **Ir a … (no seguro)**.
Es tu propia app, así que es normal. Acepta **los dos permisos** (si desmarcas alguno, la app rechaza la conexión).

## Cosas que conviene saber

- **Caducidad de 7 días.** Mientras la app de Google esté en estado *Testing*, el permiso caduca a los 7 días y hay que
  volver a pulsar "Conectar con Google". La app lo detecta y te lo indica. Para evitarlo, Google permite pasar la app a
  *In production*, pero entonces puede exigir su proceso de verificación para los permisos de Gmail; revisa sus condiciones
  actuales antes de hacerlo.
- **Despliegue.** En un servidor real hace falta HTTPS, `DEBUG = False`, registrar en Google la URL de retorno real
  (`https://tu-dominio/correo/oauth/callback/`) y ponerla también en `.env` como `GOOGLE_REDIRECT_URI`.
- **Privacidad.** Los tokens se guardan cifrados. De cada correo vinculado a un contacto se guarda una copia del asunto,
  remitente, destinatarios y fecha (no del cuerpo) para poder mostrarlo en el historial. Si se borra el contacto, se borra también.
- **Permisos mínimos.** Solo se pide leer y enviar. La app no puede borrar, archivar ni marcar como leído.

## Limitaciones actuales

- Los correos HTML se muestran como texto plano (por seguridad no se renderiza HTML).
- Se ven los nombres de los adjuntos, pero no se pueden descargar ni enviar adjuntos.
- La bandeja solo avanza ("Siguiente"); para volver atrás, usa el botón atrás del navegador.
- Solo se lee la bandeja de entrada.

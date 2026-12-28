# AI Job Radar

Bot diario en Python (sin dependencias externas) que revisa **5 plataformas oficiales** buscando trabajos recientes de **IA, Computer Vision, Machine Learning y Python**, y envía un resumen limpio a **Discord** todos los días a las **12:00 PM hora Colombia (17:00 UTC)** usando **GitHub Actions** (100% gratis en la nube).

## Plataformas monitoreadas
1. **Freelancer.com** — RSS oficiales de *Computer Vision, Machine Learning, Deep Learning, Artificial Intelligence y Python*
2. **RemoteOK** — API pública JSON
3. **Himalayas** — API pública JSON
4. **Remotive** — API pública JSON
5. **Jobicy** — API pública JSON

## Cómo activarlo en GitHub (2 minutos)
1. Crea un repositorio **privado** nuevo en GitHub llamado `ai-job-radar` (sin README ni .gitignore).
2. Sube esta carpeta desde PowerShell:
   ```powershell
   cd C:\Users\mateo\ai-job-radar
   git remote add origin https://github.com/TU_USUARIO/ai-job-radar.git
   git branch -M main
   git push -u origin main
   ```
3. En tu repositorio de GitHub ve a **Settings → Secrets and variables → Actions → New repository secret**:
   - **Name:** `DISCORD_WEBHOOK_URL`
   - **Secret:** pega tu URL del webhook de Discord.
4. Ve a la pestaña **Actions → Daily AI Job Radar → Run workflow** para probarlo desde la nube.

A partir de ahí correrá solo **todos los días al mediodía (hora Colombia)** y guardará `seen_jobs.json` para no repetirte ofertas.

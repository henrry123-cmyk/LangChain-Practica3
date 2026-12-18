# Casa y Sazón — frontend

Interfaz propia en React, TypeScript, Vite y Tailwind CSS para Chef Personal IA.

## Desarrollo local

Desde esta carpeta instala las dependencias y crea la configuración local:

```powershell
npm install
Copy-Item .env.example .env
npm run dev
```

Vite muestra la dirección local, normalmente `http://localhost:5173`. Ajusta
`VITE_API_URL` en `.env` si FastAPI no está en
`http://localhost:7777`.

El frontend ofrece registro e inicio de sesión, historial privado por usuario,
chat JSON con citas de las fuentes, cambio de tema claro/oscuro y carga/listado
de recetarios PDF. Las peticiones autenticadas usan el token Bearer de FastAPI.

## Producción

```powershell
npm run build
npm run preview
```

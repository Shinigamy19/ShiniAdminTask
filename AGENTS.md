# Reglas para agentes AI en este repositorio

Las reglas se escribieron en español porque así trabaja el equipo; los mensajes de
commit y los comentarios de código van en inglés (Conventional Commits). La
documentación para personas está en `README.md`.

## El proyecto

ShiniAdminTask es un administrador de tareas para Windows: capa de datos en Rust
(`rust_core`, compilada como `shini_core.pyd` vía pyo3) con APIs nativas de
Windows, e interfaz PyQt6 (`ui/`). El objetivo es fluidez, información útil y
bajo consumo; las regresiones de rendimiento se tratan como defectos.

## Antes de empezar

- Ejecutar `git status` y `git diff` primero: respetar los cambios no
  commiteados de otros; no sobrescribirlos silenciosamente.
- No commitear, empujar ni publicar sin pedido explícito del usuario, salvo los
  commits de unidad de trabajo sobre la rama de feature acordada.
- No cambiar números de versión a mano: solo scripts de release.

## Entorno de build (peculiaridades conocidas)

- La sesión de agente puede tener `HOME`/`USERPROFILE` redirigidos; rustup
  entonces no encuentra los toolchains del usuario. Al invocar cargo fijar:
  `RUSTUP_HOME='C:\Users\<usuario>\.rustup' CARGO_HOME='C:\Users\<usuario>\.cargo'`
  y anteponer el bin del toolchain al `PATH`. Los proxies de `~/.cargo/bin`
  pueden estar rotos (symlinks de MSYS) y hacen fallar el build con
  "os error 448" (punto de montaje no confiable).
- Build del núcleo: `cargo build --release` dentro de `rust_core/`; el artefacto
  `target/release/shini_core.dll` se copia como `shini_core.pyd` a la raíz.
- El proyecto corre con un venv propio en `.venv/` (`requirements.txt`);
  Python 3.14. No instalar dependencias en el Python global.
- La UI y el núcleo corren en la misma máquina que alguien puede estar usando:
  abrir la app solo para verificación breve, cerrarla después, y no congelar,
  matar ni alterar procesos reales salvo sobre procesos de prueba propios.

## Verificación por tipo de cambio

- `rust_core`: `cargo build --release` más los tests de contrato
  (`python -m pytest tests/`). Los tests solo usan la interfaz pública
  (`shini_core`, `core.*`) y procesos propios, nunca procesos del sistema.
- Lógica Python: `pytest tests/` + `py_compile` de lo tocado.
- Cambios de UI: correr la app brevemente y verificar visualmente lo afectado;
  los cambios que no deben alterar la imagen se comparan contra capturas previas.
- Contrato del scanner: la UI consume tuplas `(éxito, valor-o-mensaje)` y clases
  de prioridad como `int` (constantes de Win32). Mantener esa firma al tocar
  `core/rust_processes.py`; el detalle está en tests/test_management_api.py.

## Convenciones

- Comentarios de código y mensajes de commit en inglés; Conventional Commits
  (`fix:`, `feat:`, `perf:`, `docs:`…). El texto visible del usuario (UI,
  mensajes) va en el idioma de la interfaz existente, hoy español embebido en
  `ui/main_window.py`.
- Los tests van en `tests/`, sin assertions sobre textos de la UI y sin tocar
  procesos reales del usuario.
- Mantener la API de gestión unificada: el núcleo Rust hace el escaneo e
  historial; las operaciones de gestión delegan en la capa ctypes de
  `core/processes.py` cuando el Rust no las implementa.

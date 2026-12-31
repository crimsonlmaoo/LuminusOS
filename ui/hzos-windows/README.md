# HZOS Windows demo

Build the standalone freeform launcher APK from the repo root:

```powershell
python -u -X utf8 ui\hzos-testapps\build.py
python -u -X utf8 ui\hzos-windows\build.py
```

The output is `artifacts\hzos-windows\hzos-windows-demo.apk`. The app launches HZOS Calculator, Calendar, Notes, and Clock in Android freeform tasks. See [docs/APP_WINDOWS.md](../../docs/APP_WINDOWS.md) for the Shell integration call and the parent-run ADB test script.

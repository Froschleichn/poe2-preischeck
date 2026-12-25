@echo off
where pyw >nul 2>nul && (start "" pyw -3 "%~dp0preischeck.pyw") || (start "" pythonw "%~dp0preischeck.pyw")

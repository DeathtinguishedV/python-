$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
python -m PyInstaller --noconfirm --clean --onefile --windowed --name "金融实体对齐系统" --add-data "data;data" --add-data "benchmark;benchmark" --hidden-import "src.data_collector" --hidden-import "src.entity_extractor" --hidden-import "financial_text_pipeline" --hidden-import "pypdf" --exclude-module streamlit --exclude-module sentence_transformers --exclude-module torch --exclude-module pytest --exclude-module IPython --exclude-module matplotlib --exclude-module pandas --exclude-module pyarrow desktop_app.py
if ($LASTEXITCODE -ne 0) { throw "exe 构建失败。" }
Write-Output "构建完成：$PSScriptRoot\dist\金融实体对齐系统.exe"

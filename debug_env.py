from pathlib import Path
from dotenv import dotenv_values

path = Path('.') / '.env'
print('path exists:', path.exists())
print('path absolute:', path.resolve())
text = path.read_text(encoding='utf-8')
print('raw text lines:')
for i, line in enumerate(text.splitlines(), start=1):
    print(f'{i}: {repr(line)}')
print('---')
print('dotenv_values:')
print(dotenv_values(path))
print('---')
print('raw bytes:')
print(path.read_bytes())

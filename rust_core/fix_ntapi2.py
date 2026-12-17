s=open('Cargo.toml','r',encoding='utf-8').read()
s=s.replace('ntapi = { version = "0.4", features = ["win32"] }','ntapi = { version = "0.4", features = ["default"] }')
open('Cargo.toml','w',encoding='utf-8').write(s)
print('Fixed ntapi feature')
PY
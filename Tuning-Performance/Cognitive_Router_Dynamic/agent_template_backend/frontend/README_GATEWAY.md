# Frontend adaptado ao Agent Gateway

Inicie o frontend neste diretorio:

```bash
python -m http.server 5173
```

Abra `http://localhost:5173`, informe `http://localhost:8010` em **Backend URL** e selecione `Enterprise / Cognitive`. A porta `8010` e o Agent Gateway; a porta `8000` e o backend com `execution_mode=dynamic`.

# Contador de Pessoas — cercas virtuais com OpenCV

Sistema de visão computacional que conta pessoas entrando e saindo de salas.
Você desenha **cercas virtuais** sobre a imagem da câmera; quem atravessa a
cerca no sentido de **entrada** soma 1 e quem atravessa no sentido de **saída**
subtrai 1. Um **painel web em tempo real** mostra quantas pessoas estão em cada
sala agora e o total que já entrou desde o início da contagem.

O **nome do evento é parametrizável** (pelo painel, pelo `config.yaml` ou pela
variável `EVENT_NAME`), então dá para deixar para definir depois.

```
Câmera ──► Detecção (YOLO/MOG2) ──► Rastreio (IDs) ──► Cercas ──► Contagem ──► SQLite
                                                                     │
                                         Painel (HTML/CSS/JS) ◄── WebSocket + MJPEG
```

## Funcionalidades

- **Cercas virtuais desenhadas no navegador**: clique em dois pontos sobre o vídeo, arraste as pontas para ajustar e
  use "Inverter sentido". Uma seta verde mostra para que lado é "dentro".
- **Várias salas e várias câmeras**; uma sala pode ter várias portas (cercas).
- **Cerca entre duas salas** (`Sala do outro lado`): entrar em uma conta como sair da outra, sem inflar o total do evento.
- **Painel em tempo real** (WebSocket): presentes agora, total que já entrou, saídas, pico de público, lotação por sala
  (com alerta "quase cheia" / "lotada"), gráfico de ocupação e feed de movimentos.
- **Modo telão** (botão de tela cheia, ou abra `http://endereço:8000/#tv` em uma smart TV): vídeo ao vivo com as
  cercas e as pessoas desenhadas, número de presentes em destaque, avisos animados de "+1 Entrada / −1 Saída" sobre
  o vídeo e lotação por sala. Tema claro/escuro e layout responsivo para celular.
- **Ajuste manual** (+1/−1) por sala para o operador corrigir a contagem.
- **Persistência**: cada movimento é gravado no SQLite. Se o servidor reiniciar, a contagem continua de onde parou.
- **Zerar contagem** abre uma nova sessão (o histórico anterior continua no banco).
- **Exportação CSV** (abre direto no Excel).
- **Token de administrador** opcional para proteger as alterações.

## Como rodar

Requisitos: Python 3.11+.

```bash
cd contador-pessoas
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python -m app                      # abre em http://localhost:8000
```

Na primeira execução o servidor cria `config/config.yaml` a partir de `config/config.example.yaml`. A configuração de
exemplo usa uma **câmera simulada** (`source: synthetic`) com pessoas atravessando uma porta, para você ver o sistema
funcionando sem câmera nenhuma.

Definindo o nome do evento na hora de subir:

```bash
EVENT_NAME="Congresso 2027" python -m app
```

### Windows

1. Instale o **Python 3.11 ou mais novo** em https://www.python.org/downloads/ e marque
   **"Add python.exe to PATH"** na primeira tela do instalador.
2. Baixe o projeto (botão *Code → Download ZIP* no GitHub, ou `git clone`) e extraia, por exemplo, em
   `C:\contador-pessoas`.
3. Dê dois cliques em **`gerar-modelo.bat`**. Ele roda uma vez só, pode levar alguns minutos (baixa umas centenas de
   MB) e cria `models\yolov8n.onnx`. Depois apaga as ferramentas temporárias.
4. Dê dois cliques em **`iniciar.bat`**. Na primeira vez ele instala as dependências e cria `config\config.yaml`
   (com a configuração de webcam de frente para a porta). Depois abre o painel no navegador.
   Para parar, feche a janela preta.

Outras dicas:

- **`testar-webcam.bat`** mostra quais webcams o Windows encontrou e o número de cada uma. Use esse número em
  `source:` no `config\config.yaml` (abra com o Bloco de Notas). Se só houver uma, normalmente é `"0"`.
- Se a webcam não abrir: feche Teams/Zoom/Câmera do Windows (só um programa usa a câmera por vez) e confira
  **Configurações → Privacidade e segurança → Câmera → "Permitir que aplicativos da área de trabalho acessem a câmera"**.
- Na primeira execução o **Firewall do Windows** pergunta se o Python pode usar a rede. Permita em **redes
  privadas** para abrir o painel em outro computador ou TV da mesma rede: `http://IP-DESTE-PC:8000` (o IP aparece
  em `ipconfig`, linha "Endereço IPv4").
- **Porta 8000 ocupada?** O contador escolhe sozinho a próxima porta livre (8001, 8002...) e abre o navegador
  nela. O endereço certo aparece na janela preta ("Painel: http://localhost:..."). Se o contador já estiver aberto,
  ele não abre uma segunda cópia: só abre o painel existente. Para usar sempre uma porta fixa, mude `port:` em
  `server:` no `config\config.yaml`. Para descobrir qual programa está na 8000: `netstat -ano | findstr :8000`
  (o último número é o PID, que aparece no Gerenciador de Tarefas, aba Detalhes).
- O nome do evento pode ser trocado no próprio painel. Para defini-lo ao iniciar, edite `event_name` no
  `config\config.yaml`.
- Para usar o terminal (PowerShell) em vez dos `.bat`:

  ```powershell
  cd C:\contador-pessoas
  py -3 -m venv .venv
  .venv\Scripts\Activate.ps1      # se bloquear: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
  pip install -r requirements.txt
  copy config\config.frente-porta.yaml config\config.yaml
  $env:EVENT_NAME = "Meu Evento"   # opcional
  python -m app
  ```

### Usando uma câmera de verdade

Edite `config/config.yaml`:

```yaml
cameras:
  - id: cam-1
    name: Porta principal
    source: "0"                                  # webcam USB
    # source: "rtsp://usuario:senha@192.168.0.10:554/stream1"   # câmera IP
    # source: "videos/porta.mp4"                 # arquivo de vídeo
    detector: yolo
    anchor: bottom
```

Ou apenas `CAMERA_SOURCE=0 python -m app` para trocar a fonte da primeira câmera.

Depois abra **Cercas & Salas** no painel, cadastre as salas e desenhe as cercas sobre a imagem.

### Escolhendo o detector

| Detector | Quando usar | Observações |
|---|---|---|
| `yolo` | Câmera em ângulo (vista frontal/diagonal), ambientes movimentados | Mais preciso. Precisa do modelo ONNX (abaixo). Use `anchor: bottom` (pés). |
| `rknn` | A mesma YOLOv8, na **NPU** de placas Rockchip (Orange Pi 3B/5) | Veja a seção "Orange Pi 3B". |
| `mog2` | Câmera **de teto** (vista de cima), fundo estável | Não precisa de modelo. Pessoas muito juntas podem virar um só blob. Use `anchor: center`. |
| `hog` | Só como alternativa no OpenCV 4.x | Removido no OpenCV 5. |

#### Modelo YOLO

O detector `yolo` usa o `cv2.dnn` do OpenCV para rodar um modelo YOLO exportado para ONNX. Para gerar o arquivo:

```bash
pip install ultralytics            # só para exportar; não é necessário em produção
yolo export model=yolov8n.pt format=onnx opset=12 imgsz=640
mv yolov8n.onnx models/
```

YOLO11 também funciona (`layout: v8`). Para YOLOv5, use `layout: v5` em `yolo:` no `config.yaml`.

## Regras de contagem

1. Cada cerca é um segmento de reta. Atravessar no sentido da **seta verde** (para dentro) = **entrada** (+1);
   no sentido contrário = **saída** (−1).
2. Só conta quem atravessa o **segmento** — quem passa ao lado da porta, fora da linha, não é contado.
3. **Zona morta (histerese)** em volta da linha: quem para em cima da cerca e "balança" não gera contagens repetidas.
   Ajuste em `counting.hysteresis_ratio`.
4. Uma pessoa só é considerada após aparecer em `tracker.min_hits` quadros seguidos (filtra ruído).
5. A ocupação nunca fica negativa (`counting.clamp_occupancy_at_zero`). A saída ainda é registrada no histórico.
6. **"Já entraram"** = todas as entradas desde o início da contagem (não diminui com as saídas).
   **"Presentes agora"** = soma da ocupação de todas as salas. Cadastre salas que não se sobrepõem.
7. Passagens entre duas salas monitoradas (cerca com "sala do outro lado") não contam como novas entradas no evento.

## Webcam de frente para a porta (configuração pronta)

Se a webcam fica **dentro da sala olhando para a porta**:

```bash
cp config/config.frente-porta.yaml config/config.yaml
# gere models/yolov8n.onnx (seção "Modelo YOLO") e então:
python -m app
```

Nessa montagem, quem **entra** vem na direção da câmera (os pés **descem** na imagem) e quem **sai** se afasta
(os pés **sobem**). Por isso o preset usa:

- `detector: yolo`: o MOG2 não serve de frente, porque as pessoas se sobrepõem.
- `anchor: bottom`: a posição dos **pés** decide de que lado da cerca a pessoa está.
- Cerca **horizontal no chão**, logo depois da porta, do lado de dentro, cobrindo toda a largura do vão, com a
  **seta verde apontando para baixo** (para a câmera). Se a seta estiver para cima, clique em "Inverter sentido".

Instalação recomendada:

- Prenda a webcam **alta** (2,2 a 3 m) e **inclinada para baixo** (30° a 45°), não na altura do rosto. Assim, quem
  vem atrás não fica escondido e os pés aparecem.
- O **chão** dos dois lados da cerca precisa aparecer inteiro na imagem (cerca de 1 m antes e 1 m depois da linha).
- Não desenhe a cerca no batente nem do lado de fora: quem só passa pelo corredor e aparece pelo vão da porta
  não deve cruzá-la.
- Se a porta der para a rua ou para uma janela clara, ajuste a exposição da webcam. Contraluz deixa as pessoas
  escuras e piora a detecção.

## Orange Pi 3B

O sistema roda inteiro na placa (câmera, contagem e painel). Use o sistema oficial **Ubuntu 22.04** ou
**Debian 12** da Orange Pi (com área de trabalho, se quiser o painel numa TV ligada ao HDMI), uma webcam USB e uma
fonte de 5 V/3 A.

```bash
# copie a pasta contador-pessoas para a placa (pendrive, scp ou git clone) e então:
cd contador-pessoas
bash orangepi/instalar.sh            # instala, configura e liga o serviço (sobe sozinho no boot)
bash orangepi/instalar.sh --kiosk    # idem + abre o painel em tela cheia (modo TV) ao ligar
```

O instalador:

- cria o `.venv` e instala as dependências;
- instala o runtime da NPU (`rknn-toolkit-lite2` e `librknnrt.so`) e testa se ela responde;
- cria `config/config.yaml` a partir de `config/config.orangepi.yaml` (webcam de frente para a porta);
- **sem NPU**, troca sozinho para o modo só-CPU (`detector: yolo` com `models/yolov8n-320.onnx`);
- registra o serviço `contador-pessoas` no systemd e põe o usuário no grupo `video`.

Depois, de qualquer computador ou celular na mesma rede: `http://IP-DA-PLACA:8000`.
Logs: `journalctl -u contador-pessoas -f`. Reiniciar: `sudo systemctl restart contador-pessoas`.

**Desempenho esperado** (YOLOv8n, estimativa; não medido numa placa real):

| Modo | Detector | Quadros por segundo |
|---|---|---|
| NPU (padrão) | `rknn` + `models/yolov8n-rk3566.rknn` | ~8 a 12 |
| Só CPU | `yolo` + `models/yolov8n-320.onnx`, `input_size: 320` | ~3 a 5 |
| Só CPU | `yolo` + `models/yolov8n.onnx`, `input_size: 640` | ~1 a 2 (lento demais para porta) |

Para contar uma porta bastam uns 6 quadros por segundo. Abaixo disso, quem passa correndo pode ser perdido.

**Dicas:**

- Use dissipador (de preferência com ventoinha): a placa reduz a velocidade quando esquenta.
- Mantenha `frame_width: 640` e veja o painel em **outro** computador quando possível; o navegador na própria
  placa também consome CPU.
- Os modelos `.rknn` são específicos do chip. Para gerar de novo (ou para Orange Pi 5, `--alvo rk3588`), use um PC
  Linux x86_64/WSL2 com `rknn-toolkit2`:

  ```bash
  pip install rknn-toolkit2==2.5.0 "setuptools<81" onnx opencv-python-headless numpy pydantic pyyaml
  python tools/converter_rknn.py models/yolov8n.onnx --alvo rk3566 --imagem foto.jpg
  ```

  A cabeça da YOLOv8 é cortada antes da DFL (o compilador da Rockchip não a aceita) e o detector `rknn` faz essa
  parte em NumPy. Com `--imagem`, o script compara o resultado do simulador da NPU com o ONNX original.

## Dicas de instalação da câmera

- **Câmera de teto** apontada para baixo, sobre a porta, é a configuração mais precisa: as pessoas não se escondem
  umas atrás das outras.
- Desenhe a cerca **atravessando toda a passagem**, um pouco para dentro ou para fora da porta (não exatamente no
  batente, onde a detecção oscila).
- Com câmera em ângulo, use `anchor: bottom` para que a posição dos pés defina o lado da cerca.
- Evite contraluz (janela/porta de vidro ao fundo) e garanta iluminação constante, principalmente com `mog2`.

## API

| Método | Rota | Descrição |
|---|---|---|
| GET | `/api/stats` | Estado atual (totais e salas) |
| GET | `/api/history` | Série temporal de ocupação |
| GET | `/api/events?limit=20` | Últimos movimentos |
| GET | `/api/config` | Evento, salas, câmeras e cercas |
| GET | `/api/health` | Saúde do serviço e das câmeras |
| GET | `/api/export.csv` | Movimentos da contagem atual em CSV |
| GET | `/api/cameras/{id}/stream` | Vídeo ao vivo anotado (MJPEG) |
| GET | `/api/cameras/{id}/snapshot.jpg` | Último quadro |
| PUT | `/api/settings` | `{"event_name": "..."}` |
| POST/PUT/DELETE | `/api/rooms[/{id}]` | Salas |
| POST/PUT/DELETE | `/api/fences[/{id}]` | Cercas |
| POST | `/api/rooms/{id}/adjust` | `{"delta": 1}` ou `{"delta": -1}` — correção manual |
| POST | `/api/reset` | Zera a contagem (`{"event_name": "..."}` opcional) |
| WS | `/ws` | Atualizações em tempo real |

Documentação interativa em `http://localhost:8000/docs`.

Se `ADMIN_TOKEN` estiver definido, as rotas que alteram dados exigem o header `X-Admin-Token` (o painel pede o token
na primeira alteração e o guarda no navegador). As rotas de leitura continuam abertas para o telão.

## Variáveis de ambiente

| Variável | Padrão | Descrição |
|---|---|---|
| `EVENT_NAME` | do `config.yaml` | Nome do evento (tem prioridade sobre o arquivo a cada início) |
| `CONFIG_PATH` | `config/config.yaml` | Arquivo de configuração |
| `DB_PATH` | `data/contador.db` | Banco SQLite |
| `CAMERA_SOURCE` | — | Substitui a fonte da primeira câmera |
| `HOST` / `PORT` | `0.0.0.0` / `8000` | Endereço do servidor |
| `ADMIN_TOKEN` | — | Protege as rotas de alteração |
| `LOG_LEVEL` | `INFO` | Nível de log |

## Docker

```bash
docker build -t contador-pessoas .
docker run -p 8000:8000 -e EVENT_NAME="Meu Evento" \
  -v $(pwd)/data:/app/data -v $(pwd)/models:/app/models contador-pessoas
```

Para webcam USB no Linux, acrescente `--device /dev/video0`.

## Estrutura do projeto

```
app/
  config.py            # modelos de configuração (Pydantic) + gravação atômica do YAML
  main.py              # monta o FastAPI e inicia câmeras/serviços
  vision/
    sources.py         # webcam / RTSP / arquivo / cena simulada (com reconexão)
    detectors.py       # YOLO ONNX (cv2.dnn), YOLO na NPU Rockchip (rknn), MOG2, HOG
    tracker.py         # rastreador por centróide com predição de velocidade
    geometry.py        # cruzamento de cerca com histerese (puro, testável)
    pipeline.py        # thread por câmera: detecta → rastreia → conta → anota vídeo
  domain/counter.py    # regras de ocupação, totais e sessões
  storage/repository.py# SQLite (sessões e eventos)
  api/                 # rotas REST, WebSocket e esquemas de entrada
web/                   # painel: HTML, CSS e JavaScript (módulos ES, sem build)
orangepi/instalar.sh   # instalador para Orange Pi 3B (serviço systemd + modo quiosque)
tools/converter_rknn.py# converte YOLOv8 ONNX para a NPU Rockchip
tests/                 # pytest: geometria, rastreador, regras, detector e API
```

## Desenvolvimento

```bash
pip install -r requirements-dev.txt
pytest                 # testes
ruff check . && ruff format --check .
```

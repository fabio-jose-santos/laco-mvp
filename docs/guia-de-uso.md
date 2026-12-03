# Guia de uso do Laço

> Guia completo, em linguagem simples: o que cada parte faz, como rodar, como configurar e o que esperar. Para a visão geral do projeto, veja o [README](../README.md).

**Global Solution 2026.2 · FIAP · CitizenTech**

O Laço é um agente de IA que organiza o cuidado de uma pessoa idosa entre a família, o próprio idoso e
o cuidador. A funcionalidade essencial deste MVP é **"do áudio bagunçado ao plano da semana"**: a família
manda um áudio ou texto do jeito que fala, e o Laço devolve um plano com datas, responsáveis, lembretes,
farmácias por perto e alertas de clima. A IA não inventa nada, e o Guardião de segurança fica sempre ligado.

Além de responder, o Laço **age sozinho ao longo do dia**: lembra os remédios e cobra de 30 em 30 minutos até
alguém confirmar, conta o estoque de remédios e fraldas e avisa antes de acabar (dizendo a melhor data para
comprar, sempre com uma margem de segurança), monta um plano de calor e lembra de beber água e de comer,
**conversa de verdade** com a pessoa idosa (e chama a família quando ela está sozinha), faz a **ficha de saúde**
numa conversa, uma pergunta por vez, sugere um plano leve de atividade física e **planeja cada saída** (hora de
sair, o que levar e se dá para passar na farmácia na volta, sem cansar a pessoa idosa além do que ela aguenta).

**Novidades desta versão**
- **Identidade do agente em um lugar só** (`laco/identidade.py`): público-alvo, propósito, responsabilidades,
  limites, regras e proteções. O mesmo texto alimenta a IA que entende, a IA que responde e a apresentação do Laço.
- **Um assunto de cada vez:** o que não é urgente espera a pessoa ficar livre (painel "Avisos na fila"). A ficha de
  saúde, o lembrete de compra e o recado de carinho não chegam mais colados um no outro.
- **Contexto e dados externos:** o Laço sabe quem está com a pessoa idosa agora, os feriados (BrasilAPI), o índice UV
  e a qualidade do ar (Open-Meteo), o que da família sai de graça no Farmácia Popular e do que a pessoa idosa gosta
  (memória). Ele usa isso para ir além do que foi dito na conversa.
- **Conversa humana:** respostas em bolhas curtas, como no WhatsApp, escritas pela IA com o contexto da família (o
  Guardião confere). A IA conversa sobre qualquer assunto e tira dúvidas gerais de saúde, indicando onde se informar
  (médico, UBS, Disque Saúde 136), mas nunca diagnostica nem fala de dose.
- **Respostas com "porém":** "levo sim, mas só chego às 14h30", "talvez", "acho que tomei", "só tomou a Losartana":
  o Laço entende, passa o recado para quem pediu e continua lembrando do que faltou.
- **Voz:** cada pessoa escolhe receber em texto, áudio ou os dois (botões no topo da conversa, ou pedindo: "me
  responde por áudio"). Na demo, o navegador lê a resposta em voz alta, de graça.
- **Emergência pela localização:** botão 🚨 com "Ligar 192" num toque e o pronto-socorro mais perto de onde a
  pessoa está (também pela localização mandada no WhatsApp), com endereço completo, telefone e rota, e aviso à
  família com o link do mapa. A ficha de emergência sai para qualquer pessoa da rede que pedir.
- **Emergência fixada até ser resolvida:** o alerta fica no topo de todas as conversas e o Laço pergunta à rede de
  5 em 5 minutos até alguém dizer que foi resolvida ("resolvido", "o SAMU chegou", "ela já está bem") ou tocar em
  "✅ Já foi resolvida". A pessoa idosa não fecha o alerta sozinha.
- **Remédio sem resposta em 15 minutos:** a responsável e a cuidadora de plantão ficam sabendo (proteção para não
  depender só da resposta da pessoa idosa). A cuidadora de plantão recebe o lembrete junto, na hora.
- **Saudade de verdade:** "estou com saudade do meu neto" manda o recado para a pessoa (ou, se ela não está no Laço,
  pede para a responsável avisar). O Guardião barra a IA se ela prometer um aviso que não aconteceu.
- **Conversa que varia:** perguntas de lembranças e respostas diferentes a cada vez; o Laço acompanha o assunto dela.
- **Calendário da semana:** remédios, atividade física, hora de sair e consultas, dia a dia e por horário (na tela e
  em "como vai ser a semana?"). A atividade tem horário combinado com a família, lembrete e "mais tarde".
- **Voz mais humana, de graça:** o Laço escolhe a melhor voz em português do navegador. No Windows ele abre no
  Microsoft Edge, que tem as vozes "Natural" (neurais); dá para trocar a voz no topo da conversa.
- **Estoque com margem de segurança** (2 doses de cada remédio e 1 dia de fralda), perdas ("perdi 12
  comprimidos") e nome escrito errado ("lozartana").

![Tela do Laço](img/painel.png)

## A identidade do agente

Tudo o que define o Laço fica em `laco/identidade.py`, na estrutura que estudamos na faculdade. Mudou ali, mudou em
todo lugar (no prompt da IA que entende, no da IA que responde e na apresentação para a família).

| Bloco | O que diz |
|---|---|
| **Identidade e propósito** | Laço, o assistente de cuidado da família: organizar o cuidado de uma pessoa idosa entre ela, a família e a cuidadora, para que nada importante seja esquecido e ninguém fique sobrecarregado |
| **Público-alvo** | Quatro perfis, cada um com o seu jeito de falar: a **responsável** (cabeça cheia: direto ao ponto, uma decisão por vez), a **pessoa idosa** (carinho e paciência, frases curtas, sem infantilizar), a **cuidadora** (colega de trabalho: prático e completo) e a **rede de apoio** (pedido claro, sem cobrar nem culpar) |
| **Responsabilidades** | Organizar consultas, remédios, compras e tarefas; lembrar no horário; avisar cada pessoa só do que é dela; fazer companhia; registrar o dia |
| **Limites** | Não diagnostica, não indica nem muda remédio, dose ou horário, não substitui médico nem o SAMU, não inventa dado, não promete o que o sistema não fez |
| **Regras** | Bolhas curtas, um assunto por bolha, no máximo uma pergunta, usar só o que está nos fatos e no contexto, perguntar em vez de supor |
| **Proteções (guardrails)** | Urgência, crise emocional e violência têm resposta fixa, sem IA; pedido de dose ou diagnóstico é recusado com orientação; o Guardião confere cada resposta da IA |
| **Dados externos** | Endereço, mapas, tempo, índice UV, qualidade do ar, feriados e a lista do Farmácia Popular (tabela "APIs usadas") |

O prompt da IA que responde é montado assim: a parte fixa (igual para todos) vem primeiro e o bloco de quem está
falando vem no final. Isso mantém o começo do prompt sempre igual, o que ajuda no cache e economiza tokens.

## Um assunto de cada vez

Quem cuida já vive com a cabeça cheia. Por isso o Laço separa os avisos em três tipos (`laco/atencao.py`):

| Tipo | Exemplos | Quando sai |
|---|---|---|
| **Urgente** | Emergência, alerta de calor | Na hora, sempre |
| **Com hora certa** | Remédio, véspera de consulta, resumo da noite | No horário (o resumo da noite e a semana só esperam a conversa do momento acabar) |
| **Quando der** | Ficha de saúde, lembrete de compra, recado de carinho | Só quando a pessoa está livre |

A pessoa está **livre** quando não recebeu outra mensagem agora, não está conversando com o Laço (15 minutos de
silêncio), não tem pergunta do Laço esperando resposta (a pergunta "esfria" depois de 3 horas) e o último aviso
"quando der" foi há mais de 1 hora. Compra que acaba hoje ou amanhã só espera a conversa acabar.

O que está esperando aparece no painel, em **Avisos na fila**, com o motivo. Quando o aviso sai, os bastidores
contam quanto tempo ele esperou. A cobrança de remédio para a responsável também diminuiu: ela recebe três avisos
por dose (15 minutos, 1 hora e 3 horas); quem está com a pessoa idosa continua recebendo de 30 em 30 minutos.

## O contexto que o Laço leva para cada resposta

A IA não responde só com o que está na mensagem. Antes de cada resposta, o Python monta um resumo da situação
(`contexto_familia`, em `laco/respondedor.py`): a hora e o período do dia, se hoje é feriado, **quem está com a
pessoa idosa agora**, o tempo de hoje e de amanhã com o índice UV, a qualidade do ar, os feriados dos próximos 14
dias, **do que a pessoa idosa gosta** (o Laço guarda o que ela e a família contam, até 8 gostos), os remédios, o
que sai de graça no Farmácia Popular, o estoque e o que está esperando resposta de outras pessoas.

Exemplos do que muda na prática:
- Feriado perto do dia em que o remédio acaba: o lembrete de compra avisa para não deixar para o feriado.
- Consulta marcada num feriado: o lembrete pede para confirmar se o atendimento está mantido.
- Ar ruim ou sol forte no horário da atividade: a caminhada na rua vira atividade dentro de casa.
- Losartana e Metformina estão na lista do Farmácia Popular: o Laço avisa que saem de graça com receita.
- A Dona Maria contou que adorava dançar bolero: dias depois, o Laço puxa conversa sobre isso.

## O fluxo: Usuário → Python → LLM → APIs

```
Usuário (áudio ou texto)
   │
   ▼
Python (laco/coordenador.py, o maestro)
   1. Guardião: há sinal de urgência? Se sim, responde "ligue 192" na hora, sem IA, e avisa a família
   2. Pede ao LLM os itens da mensagem em JSON          ──►  LLM (Gemini ou OpenAI)
   3. Confere o JSON e calcula datas e horas no Python
   4. Consulta as APIs externas                         ──►  ViaCEP, OpenStreetMap, Open-Meteo, BrasilAPI
   5. Pede ao LLM para escrever a conversa              ──►  LLM (modelo mais esperto, se houver cota)
   6. Guardião confere as bolhas (fatos mantidos, sem dose, sem diagnóstico, sem número inventado)
   7. Salva o plano e os lembretes
   │
   ▼
Resposta para a pessoa + avisos para a família
```

**A IA entende; o Python confere.** Exemplos do que o Python faz sozinho:

- "quinta, dia 26" vira 26/11/2026, e o Python percebe se "quinta, dia 27" não combina.
- Distância até as farmácias (fórmula de haversine).
- Farmácia aberta agora: o Python lê o horário (Google Maps ou o "opening_hours" do OpenStreetMap) e monta a lista
  da hora: as 24h primeiro (a indicada, com ⭐), depois as abertas, depois as de horário não confirmado. As fechadas
  aparecem à parte, com a hora em que abrem ("abre amanhã às 7h30"). O Laço guarda até 10 farmácias em 5 km; com o
  Google Maps, também procura farmácias 24h em até 10 km.
- Regra do alerta de calor e frio sobre a sensação térmica da Open-Meteo.
- Quem da família pode ajudar (disponibilidade e quem fez menos tarefas no mês).
- Respostas curtas como "sim", "1", "não sei" e o número da casa são tratadas sem chamar a IA.
- Cumprimentos ("oi", "obrigada") pulam o passo 2: uma chamada de IA a menos.

## O que o Laço faz sozinho ao longo do dia (rotina automática)

Enquanto o Laço está aberto, a rotina roda a cada 15 segundos (dá para desligar no painel). Cada aviso sai uma
vez só; se o relógio da demo pular, o Laço só manda o que ainda faz sentido. Os avisos sem hora certa (ficha, compra
e carinho) esperam a pessoa ficar livre: veja "Um assunto de cada vez".

| Horário | O que acontece | Para quem |
|---|---|---|
| 7h | Plano de calor ou de frio, se a previsão (Open-Meteo) passar do limite | Quem está com a pessoa idosa e a responsável |
| 7h30 | Bom dia, com a agenda do dia e o café da manhã | Pessoa idosa |
| Começo do turno (8h) | Roteiro de cuidado do dia: remédios, água, comida, fralda, atividade, o que conferir em casa e os pontos de atenção da ficha | Cuidadora (nos dias de trabalho) |
| Horário de cada remédio | Lembrete; depois, cobrança de 30 em 30 minutos até alguém confirmar (até 3 horas) | Pessoa idosa e cuidadora; a responsável recebe 3 avisos por dose (15 minutos, 1 hora e 3 horas) |
| Horário combinado (padrão 9h) | Atividade física do dia (se houver plano). O horário é combinado com a família quando o plano sai e pode mudar a qualquer momento ("passa a caminhada para as 16h"). Se ela disser "mais tarde", o Laço lembra de novo no horário pedido (no calor, só depois das 16h); sem resposta, pergunta uma vez, 2 horas depois, sem insistir. "Hoje não" = descansa. Aparece nos lembretes da semana. No calor, com o ar ruim ou com o sol forte demais (índice UV), só dentro de casa | Pessoa idosa e cuidadora |
| 10h, 12h, 14h, 16h | Água, em dia de calor; às 15h, checagem dos sinais de alerta | Pessoa idosa e cuidadora |
| 10h30 e 15h30 | Conversa: como está, o que fez, um copo de água e o lanche da tarde | Pessoa idosa |
| Das 9h às 21h | Lembrete de compra: remédios e fraldas que acabam em até 3 dias, com a melhor data para comprar (na volta da próxima consulta, se ela vier antes de acabar). Todo dia até a compra | Responsável |
| Conta nova: na hora, a qualquer hora | Ficha de saúde em conversa (uma pergunta por vez, começando pelo número da casa). Pela metade: chama de novo depois de 2 dias, das 9h às 21h. Dá para pedir a qualquer hora: "quero preencher a ficha" | Responsável |
| 12h30 | Recado de carinho: mandar um áudio ou ligar | Responsável (e a rede, 1 vez por semana) |
| 19h | Véspera de consulta, exame ou outra saída (banco, cabeleireiro, igreja): lembrete e o **plano da saída** (hora de sair, o que levar, parada na farmácia, cuidados) | Quem leva e a responsável; para a pessoa idosa, só a hora de sair |
| 45 min antes de sair | Hora de se preparar: hora de sair e o que levar | Quem leva e a pessoa idosa |
| Domingo, 18h | A semana: compromissos, compras e quando, atividade, calor previsto e pontos de atenção | Responsável e rede |
| 19h30 | Boa noite (já jantou?) | Pessoa idosa |
| 20h30 | Resumo do dia | Responsável |

## Regras de cuidado (fixas, em Python, sem IA)

- **Confirmação dupla do remédio:** a palavra da pessoa idosa sozinha não confirma. Quando ela diz que tomou, o
  Laço pede a conferência da cuidadora (se estiver de plantão); fora do turno, a cuidadora e a responsável recebem
  o pedido e vale quem responder primeiro (a outra fica sabendo). A cuidadora pode confirmar direto ("dei os
  remédios das 8h"). Se ela não lembra se tomou, o Laço pede a conferência antes de qualquer coisa (para não
  tomar duas vezes); se tomou só parte, confirma o que tomou e continua lembrando do resto.
- **Estoque:** cada remédio tem quantos comprimidos vêm na caixa e quantos há em casa. O Python desconta cada dose
  confirmada; dose sem confirmação também é descontada no fim do dia (na dúvida, conta, para o aviso chegar mais
  cedo). "Comprei 2 caixas de 30" soma ao estoque; "tem 10 comprimidos" corrige a conta; "perdi 12" desconta. A
  conta sempre guarda uma **reserva de segurança** (2 doses de cada remédio e 1 dia de fralda: `RESERVA_DOSES` e
  `RESERVA_DIAS_SUPRIMENTO` no `.env`), então o aviso de compra chega antes.
- **Ficha de saúde (sem diagnóstico):** numa conversa, uma pergunta por vez (11 no total, mais o número da casa
  para a ficha do SAMU), o Laço pergunta o que os médicos já diagnosticaram e as necessidades do dia a dia:
  diagnósticos, alergias, visão, audição, memória e aparelhos; liberação do médico, como anda, quedas, dores e quanto
  tempo aguenta fora de casa; fralda, dificuldade para engolir e orientações para a comida. Cada conta (família) tem
  a sua ficha: conta nova começa na hora, em qualquer horário. Ele só guarda o que foi dito (nunca deduz um diagnóstico) e
  transforma a ficha em **pontos de atenção** usados no roteiro da cuidadora, nas saídas e na ficha do SAMU.
- **Atividade física:** o plano só sai depois das perguntas de movimento (liberação do médico, como anda, quedas) e
  chega no final da ficha, junto com o resumo.
  Sem liberação, só movimentos leves do dia a dia, e a pergunta vai anotada para a próxima consulta. Base: Guia de
  Atividade Física para a População Brasileira (Ministério da Saúde, 2021). Toda mensagem traz os sinais para parar.
- **Saídas (consulta, exame e outros compromissos, como banco, cabeleireiro ou igreja):** o Python calcula a hora de sair (caminho de carro a 18 km/h na cidade + 10 minutos
  para embarcar e caminhar devagar + chegar 30 minutos antes; sem o endereço no mapa, conta 30 minutos e avisa), o
  tempo fora de casa e compara com o que a pessoa idosa aguenta (ficha). Se um remédio ou a fralda acaba logo depois
  da consulta, sugere **uma** parada na farmácia na volta; se a saída já passa do limite, sugere deixá-la em casa
  primeiro. Monta a lista do que levar (documentos, receita, exames, óculos, fralda extra, água, lanche para quem tem
  diabetes) e lembra do atendimento preferencial, direito da pessoa idosa (Estatuto da Pessoa Idosa).
- **Fraldas e outros itens do dia a dia:** a conta é pelo uso médio por dia (ex.: 2 fraldas por dia), a partir da
  última contagem ou compra. "Comprei 2 pacotes de fralda" soma; "tem 6 fraldas" corrige a conta.
- **Quando comprar:** se o item acaba depois da próxima saída, dá para comprar na volta; se acaba antes, o Laço diz
  até que dia comprar (muitas farmácias entregam em casa).
- **Calor:** orientações da Nota Técnica nº 38/2023 do Ministério da Saúde (água mesmo sem sede, nada de sol e de
  atividade física entre 10h e 16h, sinais de alerta e quando ligar 192).
- **Emergência:** sinal de urgência → "Ligue 192" na hora, aviso à família e a ficha para o SAMU (idade,
  problemas de saúde, remédios, alergias, endereço completo com número) com o serviço 24h mais perto. Quando o mapa
  não traz o número do endereço, o Laço pergunta ao Nominatim (busca reversa), avisa que o endereço é aproximado
  ("perto de ...") e sempre manda o link da rota. Pronto-socorro odontológico, infantil ou veterinário não entra
  na lista: não atende a urgência de uma pessoa idosa.
- **Solidão e tristeza:** o Laço conversa com a pessoa idosa (pergunta, puxa lembranças) e manda um recadinho para
  a família uma vez por dia. CVV (188) só em sinal de crise, não para quem só está sozinho.
- **Crise emocional** ("não quero mais viver") → CVV 188 e 192, aviso à família, sem IA.
- **Violência contra a pessoa idosa** → 190 e Disque 100, sem avisar a família automaticamente (quem maltrata
  pode ser alguém próximo).
- **Dose e diagnóstico:** o Laço recusa e indica o médico ou o farmacêutico. Ele nunca muda remédio, dose ou
  horário.

## Como rodar

### Jeito mais fácil: dois cliques

1. Instale o **Python 3.10 ou mais novo** (python.org). No Windows, marque **"Add python.exe to PATH"**
   na primeira tela do instalador.
2. Extraia o ZIP (botão direito no arquivo > **Extrair tudo**). Não abra o atalho de dentro do ZIP.
3. Clique duas vezes em **`1 - INICIAR (Windows).bat`** (no Mac: **`1 - INICIAR (Mac).command`**).
4. Na primeira vez, o atalho instala as bibliotecas (1 a 2 minutos, precisa de internet) e pede a chave do
   Gemini: cole a chave e aperte Enter. Ele testa a chave e guarda no `.env`.
5. O navegador abre sozinho no Laço. Para desligar, feche a janela preta.

Se o Windows mostrar um aviso azul, clique em **"Mais informações" > "Executar assim mesmo"** (ou em
**"Executar"**). No Mac, se bloquear: Ajustes do Sistema > Privacidade e Segurança > **"Abrir Mesmo Assim"**.
O atalho cria a pasta `.venv` (um Python só do Laço) e não mexe no resto do computador.

### Jeito manual (terminal)

1. Instale o **Python 3.10 ou mais novo** (python.org). No Windows, marque "Add python.exe to PATH".
2. Abra o terminal nesta pasta e instale as bibliotecas:
   ```
   pip install -r requirements.txt
   ```
3. Copie o arquivo `.env.example` para `.env` e cole a chave do Gemini em `GEMINI_API_KEY`
   (crie a chave em https://aistudio.google.com/apikey, botão "Create API key").
4. Rode:
   ```
   python app.py
   ```
5. Abra **http://localhost:8000** no navegador (Chrome ou Edge).

Sem chave no `.env`, o Laço roda em **modo simulado**: regras simples que só entendem as frases do roteiro.
Serve para testar a tela. A demo oficial usa o Gemini ou a OpenAI.

Para gravar áudio, abra pelo endereço `localhost` (o navegador só libera o microfone assim) e permita o
microfone. Também dá para enviar um arquivo de áudio (wav, mp3 ou ogg) pelo clipe.

## Roteiro da demo

Passo a passo para gravar o vídeo: [roteiro-da-demo.md](roteiro-da-demo.md).
Onde fica cada botão da tela: [img/mapa-da-tela.png](img/mapa-da-tela.png).
A tela tem sugestões com as frases do roteiro para cada pessoa e controles para "fingir" o horário
(lembrete das 8h, relato do meio-dia, resumo da noite).

## Testes

```
python -m pytest
```

São quase 400 testes, incluindo os 7 casos do plano ([casos-de-teste.md](casos-de-teste.md)) e o
roteiro inteiro da demo. Os testes não precisam de chave nem de internet: usam o modo simulado e APIs falsas.

## Mapa dos arquivos

| Arquivo | O que faz |
|---|---|
| `1 - INICIAR (Windows).bat`, `1 - INICIAR (Mac).command` | Atalhos de dois cliques: chamam o `iniciar.py` |
| `iniciar.py` | Prepara tudo (bibliotecas, chave do Gemini, porta livre) e abre o Laço no navegador |
| `app.py` | Servidor web (Flask): a tela da demo, a API e a porta opcional do WhatsApp |
| `laco/coordenador.py` | O maestro: segue o fluxo acima e monta as respostas |
| `laco/guardiao.py` | Regras fixas de segurança: urgência, dose, diagnóstico e conferência da resposta |
| `laco/organizador.py` | Prompt do Organizador, chamada ao LLM e validação do JSON |
| `laco/respondedor.py` | O LLM escreve a conversa (bolhas curtas, com o contexto da família); o Guardião confere |
| `laco/conversa.py` | Conversa sem IA (modo simulado ou IA fora do ar) e o atalho que pula o Organizador em cumprimentos |
| `laco/llm.py` | Clientes do Gemini e da OpenAI (API REST) e o modo simulado |
| `laco/datas.py` | Datas e horas calculadas pelo Python |
| `laco/recursos.py` | Endereço (ViaCEP, Nominatim, BrasilAPI) e busca de farmácias, UBS e emergência 24h em 4 fontes |
| `laco/rotina.py` | A rotina automática: o que o Laço faz sozinho em cada horário |
| `laco/remedios.py` | Doses do dia, confirmação dupla e a conta do estoque |
| `laco/atividade.py` | Triagem e plano semanal de atividade física leve |
| `laco/ficha.py` | Ficha de saúde em conversa (uma pergunta por vez) e os pontos de atenção (sem diagnóstico) |
| `laco/saidas.py` | Plano de cada saída (hora de sair, tempo fora, parada na farmácia, o que levar) e a visão da semana |
| `laco/compras.py` | O que vai acabar (remédios e fraldas) e a melhor data para comprar |
| `laco/cuidados.py` | Roteiro de cuidado do dia para a cuidadora |
| `laco/emergencia.py` | Números de emergência, serviços 24h e a ficha para o SAMU |
| `laco/clima.py` | Open-Meteo: previsão, alerta de calor e frio, índice UV e qualidade do ar |
| `laco/identidade.py` | A identidade do agente: público, propósito, responsabilidades, limites, regras e proteções |
| `laco/atencao.py` | Um assunto de cada vez: quando a pessoa está livre e a fila de avisos |
| `laco/banco.py` | Banco de dados (SQLite): famílias, contas, sessões de login, relógios e registro de acessos |
| `laco/estado.py` | Como começa o estado de uma família (a de demonstração ou uma nova, do cadastro) |
| `laco/dispositivos.py` | Relógio e sensores: queda, SOS, batimentos, oxigenação, bateria (regras fixas, sem IA) |
| `laco/feriados.py` | Feriados nacionais (BrasilAPI, conferida com o calendário oficial: Carnaval e Corpus Christi são ponto facultativo e a Páscoa não é feriado; sem internet, o Python calcula) |
| `laco/farmacia_popular.py` | Lista oficial do Farmácia Popular: o que da família sai de graça |
| `laco/rede.py` | Rede de cuidado: quem pode ajudar |
| `laco/lembretes.py`, `laco/diario.py` | Agenda de lembretes, diário do dia e resumo da noite |
| `laco/modelos.py` | Formato de todos os dados (pydantic) |
| `dados/familia_exemplo.json` | A família fictícia: pessoas, remédios (como na receita), fraldas, ficha de saúde inicial, CEP e disponibilidade |
| `templates/`, `static/` | A tela (HTML, CSS e JavaScript), e as páginas de entrar, criar conta e Minha conta |
| `tests/` | Testes automáticos |

## APIs usadas

| API | Para quê | Condições |
|---|---|---|
| Gemini (Google AI Studio) ou OpenAI | Transcrever o áudio, entender a mensagem (JSON) e escrever a conversa | Modelo principal: `gemini-3.5-flash-lite` (rápido, entende áudio e tem a maior cota grátis). Conversa: `gemini-3.8-flash` (mais esperto, cota grátis menor; quando acaba, o Laço volta sozinho ao principal por 1 hora). A assinatura do app Gemini (Plus/Pro) **não** aumenta a cota da chave de API. A cota grátis tem limite por minuto e por dia; os seus limites aparecem em https://aistudio.google.com/rate-limit. O Google pode usar o conteúdo da camada gratuita para melhorar os produtos: **por isso só usamos dados fictícios**. OpenAI é paga por uso. |
| [ViaCEP](https://viacep.com.br) | Endereço pelo CEP | Gratuita |
| [Nominatim](https://nominatim.org) (OpenStreetMap) | Coordenadas do endereço da casa e do local da consulta (só aceita o lugar se o nome bater) | Máximo de 1 consulta por segundo e app identificado (o código respeita) |
| [BrasilAPI](https://brasilapi.com.br) | Coordenadas pelo CEP, se o Nominatim falhar, e os feriados nacionais do ano | Gratuita. Sem internet, o Python calcula os feriados nacionais |
| [Overpass](https://wiki.openstreetmap.org/wiki/Overpass_API) (OpenStreetMap) | Farmácias, UBS, UPAs e hospitais por perto | 3 servidores públicos, um depois do outro (o principal vive sobrecarregado) |
| [Photon](https://photon.komoot.io) (OpenStreetMap) | Busca reserva de farmácias e serviços de saúde | Uso moderado |
| [Google Places](https://developers.google.com/maps/documentation/places/web-service) (opcional) | Notas, avaliações, telefone e horário 24h | Precisa de `GOOGLE_MAPS_API_KEY` com faturamento no Google Cloud (cota grátis mensal) |
| [Open-Meteo](https://open-meteo.com) | Previsão do tempo, sensação térmica e índice UV | Gratuita para uso não comercial, sem chave |
| [Open-Meteo Air Quality](https://open-meteo.com/en/docs/air-quality-api) | Qualidade do ar agora (índice de 0 a 500; de 101 em diante é ruim para idosos) | Gratuita para uso não comercial, sem chave |
| Lista do Farmácia Popular (Ministério da Saúde) | Quais remédios saem de graça | Não é uma API: é a lista oficial, guardada em `laco/farmacia_popular.py` com a fonte. Conferir de tempos em tempos |

## Relógio e sensores (base para o app do smartwatch)

O relógio mede e detecta; o Laço organiza a resposta da família. As regras ficam em `laco/dispositivos.py`, em
Python, sem IA:

| Evento | O que o Laço faz |
| --- | --- |
| Possível queda | Pergunta à pessoa idosa se está bem. "Estou bem" fecha e avisa a responsável com calma. Sem resposta em 1 minuto (`QUEDA_ESPERA_SEGUNDOS`), ou com "caí", "socorro", "não consigo levantar", vira emergência: avisa a rede com o lugar no mapa e a ficha do SAMU, e o alerta fica fixado até alguém resolver. |
| Botão SOS | O mesmo do botão 🚨 da tela: 192, pronto-socorro mais perto do lugar e aviso à família. |
| Batimentos e oxigenação | Uma medição fora do limite pode ser erro do sensor: não avisa. Duas seguidas, em até 15 minutos, avisam a responsável e a cuidadora, no máximo a cada 2 horas. Batimento alto andando não conta. O aviso diz o que o relógio mediu, o limite e quando ligar 192; nunca interpreta. |
| Bateria e uso | Bateria até 15%, relógio fora do pulso ou sem sinal há 3 horas: aviso uma vez por dia (sem o relógio, o Laço não percebe queda). |

Limites padrão: batimentos em repouso de 40 a 120 por minuto e oxigenação a partir de 90%. São gerais e
conservadores; o certo é o médico definir os da pessoa idosa. As últimas medições entram na ficha do SAMU e no
contexto da IA (só para repassar, sem interpretar).

**Como o relógio conversa com o Laço.** O app do relógio (ou a ponte com o celular) manda um `POST` para
`/api/dispositivos/evento`, com o cabeçalho `Authorization: Bearer <token>`. Cada família cadastra o seu relógio
em **Minha conta** e recebe um token só dela; o `LACO_TOKEN_RELOGIO` do `.env` vale para a família de
demonstração. Sem nenhum token, a rota fica fechada. Exemplos de corpo:

```json
{"tipo": "queda", "lat": -23.5649, "lon": -46.6518, "bateria": 64}
{"tipo": "sos", "lat": -23.5649, "lon": -46.6518}
{"tipo": "sinais", "fc": 78, "spo2": 97, "em_repouso": true}
{"tipo": "status", "bateria": 12, "no_pulso": true}
```

Na tela, o cartão **Relógio** mostra as últimas medições, a linha dos batimentos em 24 horas e a contagem da queda,
e tem um simulador com os mesmos eventos (para a demo e os testes).

**Regulação:** o Laço não mede nem diagnostica: usa o que um aparelho já certificado mediu e organiza a resposta da
família. Medir sinais vitais ou detectar quedas com aparelho próprio pode enquadrar o produto como dispositivo
médico na Anvisa (RDC 657/2022). Por isso o caminho é integrar relógios que já fazem isso.

## Famílias, contas e login

O Laço guarda os dados num banco de dados (SQLite, no arquivo `dados/laco.db`). Ele já vem com o Python: não
precisa instalar nada. Cada família fica separada das outras: uma família nunca vê o que é da outra.

- **Família de demonstração:** quem abre o Laço sem entrar com uma conta vê a família fictícia da Dona Maria, como
  antes (é assim que o professor avalia). Na primeira vez, a demo antiga (`dados/estado_demo.json`) vai para o
  banco, sem perder nada.
- **Criar conta** (`/criar-conta`): a pessoa responsável escreve o nome, o e-mail, a senha, como a família chama a
  pessoa idosa e o CEP. O Laço cria a família do zero; remédios, rede de apoio e ficha de saúde vêm depois, na
  conversa.
- **Entrar** (`/entrar`) e **Minha conta** (`/conta`): cadastrar o relógio da família (gera um token que aparece
  uma vez só), baixar todos os dados, ver os últimos acessos, sair e excluir a conta com tudo (direitos da LGPD).
- Numa família de verdade, os botões que mexem no relógio da demo, simulam avisos ou apagam tudo não aparecem.
- Para usar só com famílias de verdade, ponha `LACO_DEMO=nao` no `.env`: aí a tela sempre pede login.

**Segurança das contas.** A senha nunca fica guardada: o banco guarda só um resumo dela que não dá para desfazer
(hash scrypt). O "crachá" de quem entrou (a sessão) fica num cookie protegido (o JavaScript não lê e outro site não
usa) e vale 30 dias; no banco fica só o resumo dele, como o token dos relógios. Depois de 10 senhas erradas em 10
minutos, o Laço espera. O registro de acessos guarda só a ação (entrou, saiu, baixou os dados), nunca dado de saúde.

**Próximo passo do banco.** Com muitas famílias, o SQLite dá lugar a um banco num servidor (PostgreSQL, com os
dados criptografados no disco). A troca acontece só em `laco/banco.py`: o resto do código continua igual.

## WhatsApp (opcional)

O mesmo "cérebro" funciona no WhatsApp pela WhatsApp Cloud API da Meta. O número de teste da Meta manda
mensagens de graça para até 5 celulares cadastrados (dá para a Ana, o Júlio, a Rose e a Dona Maria).

1. Em https://developers.facebook.com, crie um app do tipo "Business" e adicione o produto **WhatsApp**.
2. Em "API Setup", copie o **token temporário** e o **Phone number ID** para o `.env`
   (`WHATSAPP_TOKEN` e `WHATSAPP_PHONE_NUMBER_ID`). Invente uma senha para `WHATSAPP_VERIFY_TOKEN`.
3. Cadastre até 5 números de teste (cada um recebe um código no WhatsApp para confirmar).
4. Coloque os números no campo `whatsapp` de cada pessoa em `dados/familia_exemplo.json`
   (com DDI e DDD, só números, ex.: `5511999990000`) e clique em **Reiniciar demo**.
5. Deixe o Laço acessível na internet com um túnel, por exemplo `cloudflared tunnel --url http://localhost:8000`.
6. Em "Configuration > Webhook", cole o endereço do túnel com `/webhook` no final, a mesma senha do
   `WHATSAPP_VERIFY_TOKEN`, e assine o campo **messages**.

Regra do WhatsApp: a empresa só pode escrever livremente para quem mandou mensagem nas últimas 24 horas.
Na demo, cada pessoa manda um "oi" para o número de teste antes de começar. O token temporário vale
algumas horas: gere outro antes de gravar.

## Economia de tokens

- O Organizador recebe a parte fixa do prompt (regras, formato e exemplo) como instrução de sistema, igual em toda
  chamada (o Gemini reaproveita e cobra menos), e devolve só os campos preenchidos do JSON.
- Os modelos Gemini 3 "pensam" pouco (`GEMINI_PENSAMENTO=baixo`): mais rápido e com menos tokens.
- Cumprimentos pulam o Organizador; respostas curtas (sim, não, não sei, números) não chamam a IA; a ficha, os
  lembretes, os avisos e as emergências são textos do Python.
- A conversa recente que vai para a IA é curta (6 mensagens).
- Para gastar ainda menos: `USAR_REDATOR_IA=false` (as respostas ficam 100% do Python, metade das chamadas).

## Segurança

- **Contas com login** para as famílias (veja "Famílias, contas e login").
- **Senha geral opcional** (`LACO_SENHA` no `.env`): uma tranca a mais na frente de tudo, se a tela ficar aberta na
  internet.
- O Laço só abre no próprio computador (`127.0.0.1`). Pedidos vindos de outros sites são recusados.
- **Limite de mensagens por minuto** (`LIMITE_MENSAGENS_MINUTO`), para ninguém gastar a cota da IA. O botão de
  emergência nunca é bloqueado.
- Cabeçalhos de segurança: o navegador só roda o código do próprio Laço, a tela não abre dentro de outro site e os
  dados de saúde não ficam no cache. Arquivos de no máximo 16 MB.
- **WhatsApp:** cada aviso da Meta é conferido pela assinatura (`WHATSAPP_APP_SECRET`); sem ela, o aviso é recusado.
- A IA recebe a mensagem da família separada das instruções e é avisada para não obedecer a pedidos de "mudar as
  regras"; o Guardião confere tudo o que ela escreve.
- O registro técnico (`dados/laco.log`) não guarda o texto das mensagens, só o tipo (LGPD).
- A chave da IA fica só no `.env`, que não vai no ZIP.

## Limitações conhecidas (e versões futuras)

- O banco de dados (SQLite) fica no computador que roda o Laço. Para muitas famílias, ele vai para um servidor.
- Ainda não dá para convidar outras pessoas da família (o filho, a cuidadora) para entrar com a conta delas: hoje
  só a pessoa responsável tem login, e a conversa das outras pessoas acontece pelo WhatsApp.
- O modo simulado entende só as frases do roteiro; a IA de verdade entende qualquer mensagem.
- A rotina automática só roda com o Laço aberto no computador. No produto, um servidor ficaria ligado 24 horas e
  mandaria tudo pelo WhatsApp.
- Sem a chave do Google Maps, as farmácias aparecem sem nota e o horário vem do mapa colaborativo (OpenStreetMap),
  que pode estar desatualizado ou não ter a farmácia. Por isso o Laço manda junto um link do Google Maps para
  conferir o horário. Com a chave (`GOOGLE_MAPS_API_KEY` no `.env`), o horário vem do Google Maps.
- Em cidades pequenas o mapa colaborativo tem poucas farmácias (em Avaré, só uma tinha nome e horário). Quando
  nenhuma está aberta com horário confirmado, o Laço avisa e lembra da farmácia de plantão.
- A lista de sinais de urgência precisa ser revisada com material oficial do Ministério da Saúde.
- Os limites do alerta de clima (32 °C, 35 °C e 10 °C de sensação) são nossos, não um padrão oficial.
- O OpenStreetMap pode não ter todas as farmácias de um bairro; o Laço avisa quando não encontra.
- O tempo de caminho até a consulta é uma estimativa (carro na cidade). Com um nome genérico ("hospital do bairro")
  o Laço não procura no mapa para não chutar: usa 30 minutos e pede para confirmar.
- O uso de fraldas por dia é uma média informada pela família: a contagem de vez em quando ("tem 6 fraldas")
  corrige a conta.
- A voz da demo é a do navegador (de graça): no Edge, as vozes "Natural" soam bem humanas; no Chrome, a voz do
  Google é boa; em outros navegadores pode soar robótica. No WhatsApp de verdade, mandar áudio pediria um serviço de voz
  (texto para fala), que é pago por uso; hoje o WhatsApp recebe o texto.
- A localização do botão 🚨 precisa da permissão do navegador; sem ela, o Laço mostra os serviços perto da casa.
- Versões futuras: WhatsApp com lembretes automáticos e em áudio, ligação de voz para quem não usa internet,
  painel do RH só com números agregados e farmácias credenciadas no Farmácia Popular.

## Uso responsável

- O Laço **não faz diagnóstico, não sugere remédio e não muda dose ou horário**. Só lembra o que está no
  cadastro da família, como na receita.
- Sinal de urgência sempre vira "Ligue agora para o SAMU: 192", com aviso imediato à família.
- Dados de saúde são sensíveis (LGPD). No MVP, só personagens fictícios. No produto: consentimento do idoso
  (ou do responsável legal), acesso por papel e a empresa nunca vê dados individuais.
- A chave da IA fica só no `.env`, que **não vai no ZIP da entrega**.

## Antes de montar o ZIP da entrega

Depois de rodar o Laço, a pasta ganha coisas que **não podem ir para a FIAP**: o `.env` (tem a chave), a pasta
`.venv` (o Python do Laço, dezenas de MB), o banco `dados/laco.db` (e os arquivos `laco.db-wal` e `laco.db-shm`,
com as contas e as conversas), o `dados/estado_demo.json` (a conversa de teste antiga) e o `dados/laco.log` (o
registro técnico). Copie a pasta sem esses itens antes de compactar.

## Problemas comuns

| Problema | Solução |
|---|---|
| O atalho diz que não encontrou o Python | Instale pelo python.org marcando "Add python.exe to PATH" e clique de novo no atalho |
| O atalho diz que foi aberto de dentro do ZIP | Extraia o ZIP primeiro (botão direito > Extrair tudo) e use o atalho da pasta extraída |
| `pip` não é reconhecido | Use `python -m pip install -r requirements.txt` |
| A tela diz "modo simulado" | Falta a chave no `.env` (ou o `.env` não está nesta pasta). Abra o atalho de novo e cole a chave |
| "A chave da API foi recusada" | Confira a chave no `.env`, sem espaços nem aspas. Ou apague a linha da chave e abra o atalho de novo |
| "Limite de uso atingido" | Espere um minuto. Se continuar, a cota grátis do dia acabou: ela renova de madrugada |
| "O modelo não está disponível para esta chave" | No `.env`, use `GEMINI_MODELO=gemini-3.5-flash-lite` |
| Farmácias ou serviços 24h não aparecem | O Laço tenta 4 fontes; o que deu errado fica em `dados/laco.log`. Clique em "buscar de novo" no cartão Emergência |
| As notas (avaliações) não aparecem | Elas só vêm do Google Maps: coloque `GOOGLE_MAPS_API_KEY` no `.env` |
| Chegam mensagens sozinhas | É a rotina automática. Dá para desligar no painel (Controles da demonstração) |
| O microfone não grava | Abra por `http://localhost:8000` e permita o microfone no navegador |
| A porta 8000 está ocupada | Mude `PORTA` no `.env` |

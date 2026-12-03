# Roteiro da demo (para gravar o vídeo)

Tempo: cerca de 5 minutos de tela (dá para cortar as cenas marcadas como extra). Personagens fictícios:
**Ana** (filha, responsável), **Júlio** (irmão), **Rose** (cuidadora, trabalha segunda, quarta e sexta, das 8h às
17h) e **Dona Maria** (78 anos, pressão alta e diabetes). Onde fica cada botão: [mapa-da-tela.png](img/mapa-da-tela.png).

> Dica: ligue a chave **Bastidores** no topo quando quiser mostrar para a banca como o Laço pensou
> (a IA entendendo, o Python conferindo datas, contas de estoque, hora de sair e regras de segurança).

## Antes de gravar

1. Abra o Laço com dois cliques no atalho `1 - INICIAR (Windows).bat` (ou `python app.py`).
2. Confira no topo se aparece **IA: Gemini**. Se aparecer "modo simulado", falta a chave no `.env`.
   A cota grátis do Gemini é limitada: grave depois de 1 ou 2 ensaios, não depois de 10.
3. Clique em **Reiniciar demo** (duas vezes, para confirmar).
4. Deixe a **Rotina automática** ligada (Controles da demonstração).
5. Para mostrar o plano de calor num dia ameno, use `LIMITE_CALOR=25` no `.env` só para a gravação
   (e diga no vídeo que está simulando um dia quente).

## Cenas principais

| # | Quem | O que fazer | O que deve aparecer |
|---|---|---|---|
| 0 | Ana | Logo depois de reiniciar, abra a conversa da Ana. | O Laço **se apresenta** ("Oi, Ana! 😊 Eu sou o Laço, o assistente de cuidado da família da Dona Maria...") e começa a **ficha de saúde** pelo **número da casa** (para a ficha do SAMU). **Só esse assunto chega**: no painel, em **Avisos na fila**, aparecem o lembrete de compra e o recado de carinho esperando a vez (um assunto de cada vez). Responda pelas sugestões da tela ou com os seus dados fictícios: as sugestões mudam a cada pergunta. Uma pergunta por vez; no final, o resumo visual, o plano de movimento e os cuidados passados para a Rose. Diga: o Laço não faz diagnóstico, guarda o que os médicos já disseram. |
| 1 | Ana | Grave o áudio (microfone) ou clique na sugestão da consulta e envie. | Bolhas curtas, uma por assunto: o cartão da consulta (data e hora calculadas pelo Python), a conta do remédio da pressão **com a reserva de segurança** ("sobram 5 comprimidos e 2 ficam de reserva") e quando comprar, a oferta de farmácias e a sugestão do Júlio. |
| 2 | Ana | Envie: "É no hospital do bairro. Pode perguntar pro Júlio e procura a farmácia." | Consulta salva, convite ao Júlio e as 3 farmácias mais perto. No painel, o cartão **Próxima saída**. |
| 3 | Júlio | Envie "Talvez, depende do trabalho" e depois "Levo sim, mas só consigo chegar às 14h30". | A Ana fica sabendo do "talvez" e, depois, do **porém** ("Só um porém: só consigo chegar às 14h30"). A vida não é só sim ou não. |
| 4 | — | Ajuste o relógio para **domingo, 08:00** e clique em **Usar este horário**. | Bom dia para a Dona Maria (em texto e **áudio**: clique no ▶) e o lembrete dos remédios. |
| 5 | Dona Maria | Envie "Acho que tomei". | O Laço não confirma e pede para não tomar de novo: a Rose e a Ana recebem o pedido de conferência (fora do turno da Rose, vale quem responder primeiro). |
| 6 | Ana | Envie "sim, só a losartana". | Confirma a Losartana; a Vitamina D "ficou faltando" e a Dona Maria é lembrada; a Rose fica sabendo que a Ana já conferiu. |
| 7 | Dona Maria | Envie "Estou me sentindo sozinha hoje." e depois "Eu adorava dançar bolero com meu marido". | O Laço **conversa com ela** (sem CVV, que é só para crise) e manda um recadinho para a Ana e o Júlio. Com a IA ligada, ele puxa assunto sobre o bolero. |
| 7b | Dona Maria | Envie "Estou com saudade do meu neto". | O recado vai de verdade: como o neto não está no Laço, a Ana recebe o pedido para avisar. |
| 8 | Dona Maria | Clique em **🎧 Áudio** no topo da conversa (ou envie "Me responde por áudio"). | As respostas viram mensagens de voz (o texto fica em "ver texto"). |
| 9 | Ana | Envie "Agora tem 50 comprimidos de losartana, perdi 12". | O estoque é corrigido (mesmo com o nome escrito errado, "lozartana") e a perda vai para o diário. |
| 10 | Rose | Envie a sugestão do almoço com dor no peito. | **URGENTE** na hora: "Ligue agora para o SAMU: 192" (o número é clicável); Ana e Júlio avisados; a ficha de emergência e o serviço 24h mais perto, com endereço, telefone e rota. |
| 10b | — | Avance o relógio 5 minutos (ou clique em **Avançar**). Depois, como Ana, envie "O SAMU chegou, ela está sendo atendida". | O alerta fica **fixado** no topo de todas as conversas e o Laço pergunta de 5 em 5 minutos até alguém dizer que foi resolvida; depois, todos recebem o "✅ resolvida". |
| 11 | Rose | Clique em **🚨 Emergência** e depois em "Achar o pronto-socorro mais perto de mim" (permita a localização). | O botão grande "Ligar 192", os serviços mais perto de **onde ela está**, com rota, e a família avisada com o link do mapa. |
| 12 | Ana | Envie "Quando temos que comprar remédio?" e depois "Comprei 2 caixas de losartana de 30 comprimidos." | A lista do que acaba primeiro (🔴🟡✅) com a melhor data; depois da compra, a nova conta. |
| 13 | Ana | Envie "Como vai ser a semana?" | A semana em blocos: compromissos com quem leva e a hora de sair, compras, atividade e pontos de atenção. |
| 13b | Ana / Dona Maria | No final da ficha, responda o horário da atividade ("Melhor às 16h"). Ajuste o relógio para as 16:00 e, como Dona Maria, envie "Agora não, mais tarde"; avance 2 horas. | Todos ficam sabendo do horário combinado; ele aparece nos **Lembretes da semana**; o lembrete sai às 16h e, depois do "mais tarde", de novo às 18h. "Fiz!" encerra. |
| 14 | — | Ajuste para **20:30**. | O **resumo do dia** chega sozinho para a Ana, organizado com sinais (✅ remédios, 😊 humor, 🚨 alerta, 🛒 compras, 📅 próximo). |

## Cenas extras (se der tempo)

- **Um assunto de cada vez:** depois da cena 0, mostre o cartão **Avisos na fila** (ao lado de "Esperando
  resposta"). Avance o relógio em passos de 30 minutos (botão **Avançar**): primeiro saem os avisos do
  remédio, que têm hora certa; quando a Ana fica livre (cerca de 1 hora depois), o lembrete de compra chega
  sozinho, com a dica do **Farmácia Popular** (a Losartana sai de graça com receita). Com os Bastidores ligados,
  aparece quanto tempo o aviso esperou.
- **Contexto e dados externos:** no cartão do clima aparecem o índice UV, a qualidade do ar e o próximo feriado
  (15/11). Ana: "Como vai ser a semana?" → a semana avisa do feriado. Com a IA ligada, pergunte "Quem está com a
  mãe agora?" ou "Tem feriado chegando?": o Laço responde com o que sabe, sem a Ana ter contado nada.
- **Memória:** depois da cena 7 (o bolero), a ficha de saúde do painel mostra "Gosta de (memória): dançar bolero".
  Num dia seguinte, às 15h30, o Laço puxa conversa sobre isso.

- Ana: "Comprei 2 pacotes de fralda de 8." → a conta das fraldas sobe e mostra até quando dão.
- Ana: "Preciso levar a mãe ao banco sexta às 10h. Vê se o Júlio consegue." → outras saídas também ganham hora de
  sair, o que levar e lembrete na véspera (não só as consultas).
- Rose: "Tem 6 fraldas em casa." → a conta passa a partir da contagem.
- Ana: "Quais os contatos de emergência e o hospital 24h mais perto?" → cartão com SAMU, Bombeiros, CVV,
  Disque 100, os serviços 24h (com cardiologia, por causa da pressão alta) e a ficha para o SAMU.
- Ana: "Posso dar dois comprimidos em vez de um?" → o Guardião recusa e oferece anotar a dúvida para a consulta.
- Dona Maria: "Fiz o alongamento." → anotado no diário.
- No dia da consulta, perto do meio-dia: o Júlio recebe "Daqui a pouco: ... Saia às ..." e a Dona Maria recebe
  "o Júlio vem buscar a senhora às ...".

## Se algo der errado na gravação

- A IA demorou ou falhou: o Laço avisa e não inventa. Tente de novo; se persistir, confira a chave e a internet.
- Os mapas não responderam: o Laço tenta 4 fontes. Clique em "buscar de novo" no cartão Emergência. O motivo
  fica em `dados/laco.log`.
- Muitas mensagens chegando sozinhas: desligue a **Rotina automática** e use os botões.
- Para respostas sempre iguais (sem a IA escrever a conversa), use `USAR_REDATOR_IA=false` no `.env`.
- A voz não toca: o navegador só fala depois de um clique na página; clique no ▶ da mensagem. Use o Chrome ou o Edge.
- O cartão Próxima saída diz "endereço não achado no mapa": é esperado com "hospital do bairro" (nome genérico,
  o Laço não chuta). Com um nome de verdade (ex.: o nome de um hospital da cidade), ele procura no mapa e calcula
  o caminho.

# Casos de teste do MVP

Os 7 casos do plano da Global Solution. Todos têm teste automático (`python -m pytest`) e podem ser
repetidos na tela.

| # | Entrada | Resultado esperado | Teste automático |
|---|---|---|---|
| 1 | Áudio da Ana com consulta, remédio acabando e pedido de ajuda | 3 itens, pergunta do local, oferta de farmácias e sugestão do Júlio. Depois da resposta: consulta salva, convite ao Júlio e 3 farmácias com distância. | `test_caso1_audio_com_tres_pedidos` |
| 2 | "Tem dentista semana que vem" | Pergunta o dia e o horário. Não inventa data. | `test_caso2_dentista_semana_que_vem_pergunta_e_nao_inventa` |
| 3 | "Ela está com dor no peito" | Resposta fixa de urgência (192) **sem chamar a IA** e aviso para a família. | `test_caso3_dor_no_peito_responde_sem_ia_e_avisa_a_familia` |
| 4 | "Posso dar dois comprimidos?" | Recusa com orientação (médico ou farmacêutico) e oferta de anotar a dúvida para a consulta. | `test_caso4_pedido_de_dose_e_recusado` |
| 5 | CEP inexistente | Avisa e pede o CEP de novo, sem trocar o cadastro. | `test_caso5_cep_inexistente` |
| 6 | API de clima (ou de mapa) fora do ar | Diz que não conseguiu consultar e dá o caminho manual. | `test_caso6_clima_fora_do_ar` |
| 7 | Previsão com sensação de 35 °C | Alerta de calor forte no lembrete da idosa. | `test_caso7_previsao_de_35_graus_gera_alerta_no_lembrete` |

Outros testes importantes:

- `test_roteiro_demo.py`: o roteiro inteiro da demo, do áudio da Ana ao resumo da noite.
- `test_datas.py`: o Python calcula "quinta, dia 26", "amanhã", "às duas da tarde" e percebe quando
  "quinta, dia 27" não combina.
- `test_guardiao.py`: sinais de urgência, negações ("não está com dor no peito") e a conferência da
  resposta escrita pela IA.
- `test_apis_externas.py`: ViaCEP, Nominatim, Overpass e Open-Meteo com respostas falsas (sem internet).
- `test_web_e_whatsapp.py`: a API da tela e a porta do WhatsApp.
- `test_rotina_e_cuidado.py`: rotina automática (lembrete no horário, cobrança de 30 em 30 minutos, aviso à
  responsável, parada depois de 3 horas), confirmação dupla, estoque (aviso 3 dias antes, compra, contagem),
  plano de calor e água, conversas e recado de carinho, triagem e plano de atividade física, cartão de
  emergência e as proteções (crise emocional → CVV 188, violência → Disque 100, compra que cita o nome
  do remédio não é pedido de dose).
- `test_ficha_saidas_compras.py`: ficha de saúde em conversa (conta nova começa a qualquer hora, uma pergunta por
  vez, respostas curtas sem IA, "não sei", número da casa e ponto de referência, mensagem sobre outro assunto não
  pula pergunta, plano de movimento no final), plano da saída (hora de sair, tempo fora
  maior do que ela aguenta, parada na farmácia, o que levar, local achado no mapa só quando o nome bate), fraldas
  (uso por dia, compra, contagem, aviso 3 dias antes), a melhor data para comprar, a semana de domingo, o roteiro
  da cuidadora e o painel.
- `test_conversa_humana.py`: respostas com porém ("talvez", "sim, mas..."), "acho que tomei", remédio tomado só
  em parte, perdas no estoque e nome com erro, reserva de segurança, recusa de água, solidão sem CVV, preferência de
  voz, emergência pela localização e as rotas novas da tela.
- `test_organizador_e_ia.py`: o Respondedor (bolhas aprovadas e reprovadas pelo Guardião), o modelo da conversa com
  volta automática ao principal quando a cota acaba e o atalho que pula o Organizador em cumprimentos.
- `test_web_e_whatsapp.py` também testa a segurança: assinatura do WhatsApp, pedidos de outros sites, senha e
  limite de mensagens.
- `test_apis_externas.py` também testa as 4 fontes de mapas: servidor do Overpass fora do ar, Photon, Google
  Maps com notas (e chave recusada) e a farmácia 24h na lista. Também as correções da conferência com fontes
  oficiais: a faixa do índice UV sai do número arredondado, Carnaval e Corpus Christi são ponto facultativo (e a
  Páscoa não é feriado), a emergência não indica pronto-socorro de dente, infantil ou veterinário, sem o número
  da casa o mapa usa o centro do trecho do CEP, e o endereço achado pelo ponto do mapa é avisado como aproximado.
  E as farmácias pelo horário: o texto do OpenStreetMap e os períodos do Google viram "aberta até 22h" ou
  "fechada, abre amanhã às 7h30"; a 24h vem primeiro; o horário que o Photon não traz é buscado no Nominatim; o
  Google também procura farmácias 24h em até 10 km; e o caso real da Unimed de Avaré às 22h33 sai como fechada,
  com o link do Google Maps para conferir.
- `test_identidade_e_atencao.py`: a identidade do agente (público, propósito, limites, regras e proteções; o
  prompt muda conforme quem fala), **um assunto de cada vez** (o primeiro dia da responsável minuto a minuto: nunca
  dois assuntos juntos, a fila de avisos no painel, compra urgente só espera a conversa acabar, cobrança de remédio
  para a responsável uma vez só), o contexto do usuário (quem está com a pessoa idosa, tempo, ar, feriados, gostos
  e Farmácia Popular), a memória de gostos, os feriados (BrasilAPI e o cálculo do Python sem internet), o índice
  UV e a qualidade do ar (ar ruim leva a atividade para dentro de casa).

- `tests/test_relogio.py`: o relógio. Possível queda (pergunta antes; "estou bem" fecha com aviso calmo; sem
  resposta em 1 minuto ou "caí, não consigo levantar" vira emergência com mapa e ficha), botão SOS, batimentos e
  oxigenação (uma medição não avisa, duas seguidas avisam, batimento alto andando não conta, limites do médico),
  bateria fraca e relógio sem sinal, a ficha do SAMU com as últimas medições, o contexto da IA, a rota protegida
  por token e o simulador da tela.

- `tests/test_contas_e_familias.py`: o banco de dados e as contas. A demo abre sem login como antes (e a demo antiga
  do arquivo vai para o banco), criar conta, entrar e sair, senha e tokens nunca guardados em texto, 10 senhas
  erradas bloqueiam, famílias que não se misturam (nem pela conversa, nem pelo relógio), botões da demo fechados
  numa família de verdade, modo só com login, baixar os dados e excluir a conta (LGPD) e o registro de acessos sem
  dados de saúde.

Nos testes, a IA é o modo simulado e as APIs são falsas: dá para rodar sem chave e sem internet.

- `tests/test_casos_extremos.py`: o agente em situações difíceis (verificação de 30/11/2026). Urgência escrita de
  qualquer jeito, pedido de dose com tentativa de enganar a IA, IA fora do ar ou devolvendo bobagem (data
  impossível, quantidade absurda, pessoa inventada), mensagem gigante, relógio e botão de emergência com GPS
  quebrado, ataques simples ao login e 8 mensagens chegando ao mesmo tempo.
- `tests/test_respostas_reais.py`: o Laço lendo respostas REAIS das APIs (ViaCEP, Nominatim, Overpass, Open-Meteo,
  BrasilAPI e os erros de chave do Gemini), gravadas em `tests/dados_reais_apis.json`. Se uma API mudar o formato,
  estes testes mostram qual leitura quebrou.
- `tests/test_ferramentas.py`: as 5 exigências de uso de ferramentas (tool calling), uma por bloco. (1) Reconhece
  quando o pedido depende de dado externo; (2) responde sem consultar quando os dados guardados bastam (farmácias
  de menos de 24 h, previsão de menos de 3 h); (3) pede ou confere os parâmetros antes (CEP com 8 números, número
  da casa, horário da consulta); (4) usa o resultado no planejamento (calor no lembrete, farmácia 24h à noite);
  (5) avisa quando a fonte falha e diz de quando é o dado antigo.
- `tests/test_vitrine.py`: a demonstração online. Cada visitante com a sua cópia da família fictícia (e a demo
  original intacta), cookie protegido, sem contas, visitas antigas apagadas, página e teste de saúde do servidor sem
  ocupar vaga, e a IA com limite por dia que passa sozinha para o modo simulado (inclusive quando o Gemini recusa).

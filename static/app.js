"use strict";

// Estado da tela (o estado do Laço mesmo fica no servidor, em Python)
const tela = {
  dados: null,
  ativa: "ana",
  vistos: {},
  assinatura: "",
  iniciado: false,
  enviando: false,
  gravador: null,
  ultimoChat: "",
  interagiu: false,   // o navegador só deixa falar em voz alta depois de um clique ou tecla
  falados: {},        // última mensagem de voz já tocada, por pessoa
};

const CORES = { responsavel: "#0e6b5c", rede: "#3b6fb6", cuidador: "#b0623c", idoso: "#8a4f9e" };
const ROTULOS = { urgencia: "URGENTE", aviso: "Aviso", lembrete: "Lembrete", resumo: "Resumo do dia", normal: "Laço", conversa: "Laço" };
const $ = (id) => document.getElementById(id);

// ---------------------------------------------------------------------------
// utilidades
// ---------------------------------------------------------------------------
function escapar(texto) {
  return String(texto).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function formatar(texto) {
  // negrito do WhatsApp (*assim*), links clicáveis e telefones que ligam com um toque
  const links = [];
  let html = escapar(texto).replace(/https?:\/\/[^\s<]+/g, (url) => { links.push(url); return `\u0000${links.length - 1}\u0000`; });
  html = html.replace(/\*([^*\n]+)\*/g, "<strong>$1</strong>");
  html = html.replace(/\((\d{2})\) (\d{4,5})-(\d{4})/g, (m, ddd, a, b) => `<a class="tel" href="tel:+55${ddd}${a}${b}">${m}</a>`);
  html = html.replace(/(^|[^\d\/,.:])(192|193|190|188|136)(?![\d\/])/g, (m, antes, n) => `${antes}<a class="tel" href="tel:${n}">${n}</a>`);
  html = html.replace(/Disque 100\b/g, '<a class="tel" href="tel:100">Disque 100</a>');
  return html.replace(/\u0000(\d+)\u0000/g, (m, i) => {
    const url = links[Number(i)];
    const rotulo = /google\.[a-z.]+\/maps/.test(url) ? "abrir no mapa" : url.replace(/^https?:\/\//, "").split("/")[0];
    return `<a href="${url}" target="_blank" rel="noopener">${escapar(rotulo)}</a>`;
  });
}

// ---------------------------------------------------------------------------
// voz: o navegador lê as respostas em português (de graça, sem gastar a IA)
// ---------------------------------------------------------------------------
// as vozes "Natural" (neurais) do Microsoft Edge são as mais humanas e são de graça; depois, a do Google no Chrome
const PREFERENCIA_VOZ = [/Natural/i, /Online/i, /Google/i, /Francisca|Thalita|Luciana|Maria|Antonio/i];
function vozesPortugues() {
  if (!("speechSynthesis" in window)) return [];
  const vozes = speechSynthesis.getVoices().filter((v) => /^pt/i.test(v.lang));
  const nota = (v) => {
    const i = PREFERENCIA_VOZ.findIndex((r) => r.test(v.name));
    return (i < 0 ? 9 : i) + (/pt[-_]BR/i.test(v.lang) ? 0 : 5);
  };
  return vozes.sort((a, b) => nota(a) - nota(b));
}
function vozEscolhida() {
  const vozes = vozesPortugues();
  let nome = "";
  try { nome = localStorage.getItem("laco-voz") || ""; } catch (_) { /* navegador sem armazenamento */ }
  return vozes.find((v) => v.name === nome) || vozes[0] || null;
}
function vozPortugues() { return vozEscolhida(); }
function frases(texto) {
  // fala frase por frase: as pausas ficam naturais (e a voz não "atropela" uma frase na outra)
  return String(texto).split(/(?<=[.!?…])\s+|\n+/).map((f) => f.trim()).filter(Boolean);
}
function falar(textos, botao, interromper = true) {
  if (!("speechSynthesis" in window)) { avisar("Este navegador não lê em voz alta. Tente o Edge ou o Chrome.", true); return; }
  if (interromper) speechSynthesis.cancel();
  const voz = vozEscolhida();
  const natural = voz && /Natural|Online/i.test(voz.name);
  const partes = [].concat(textos).filter(Boolean).flatMap(frases);
  partes.forEach((texto, i) => {
    const fala = new SpeechSynthesisUtterance(texto);
    fala.lang = "pt-BR";
    fala.rate = natural ? 1.0 : 0.95;   // as vozes neurais já falam no ritmo certo; as outras, um pouco mais devagar
    fala.pitch = 1.0;
    if (voz) fala.voice = voz;
    if (botao && i === 0) fala.onstart = () => botao.classList.add("tocando");
    if (botao && i === partes.length - 1) fala.onend = fala.onerror = () => botao.classList.remove("tocando");
    speechSynthesis.speak(fala);
  });
}
function desenharVozes() {
  const seletor = $("voz");
  if (!seletor) return;
  const vozes = vozesPortugues();
  const atual = vozEscolhida();
  seletor.innerHTML = vozes.length
    ? vozes.map((v) => `<option value="${escapar(v.name)}"${atual && v.name === atual.name ? " selected" : ""}>${escapar(v.name.replace(/ - Portuguese.*$/i, "").replace(/^Microsoft /, ""))}${/Natural|Online/i.test(v.name) ? " ★" : ""}</option>`).join("")
    : '<option value="">sem voz em português</option>';
  const natural = vozes.some((v) => /Natural|Online/i.test(v.name));
  $("voz-dica").hidden = natural;
}
function duracaoFala(texto) {
  const segundos = Math.max(2, Math.round(String(texto).split(/\s+/).length / 2.6));
  return `${Math.floor(segundos / 60)}:${String(segundos % 60).padStart(2, "0")}`;
}
if ("speechSynthesis" in window) speechSynthesis.onvoiceschanged = () => desenharVozes();
setTimeout(desenharVozes, 300);
$("voz").addEventListener("change", (e) => {
  try { localStorage.setItem("laco-voz", e.target.value); } catch (_) { /* navegador sem armazenamento */ }
  falar(`Oi! Esta é a minha voz. Tudo bem com ${tela.dados ? "vocês" : "você"}?`);
});
["click", "keydown", "touchstart"].forEach((evento) => document.addEventListener(evento, () => { tela.interagiu = true; }, { once: false, passive: true }));

function tocarNovas() {
  // toca sozinho as respostas novas em áudio para a pessoa da conversa aberta (depois de um clique na página)
  const d = tela.dados;
  const novas = d.mensagens.filter((m) => m.de === "laco" && m.para === tela.ativa && m.voz
    && numeroId(m.id) > (tela.falados[tela.ativa] || 0));
  if (!novas.length) return;
  tela.falados[tela.ativa] = Math.max(...novas.map((m) => numeroId(m.id)));
  if (tela.interagiu) falar(novas.map((m) => m.fala || m.texto), null, false);
}
function numeroId(id) {
  return parseInt(String(id).replace(/\D/g, ""), 10) || 0;
}
function iniciais(nome) {
  const partes = nome.replace(/^(Dona|Seu)\s+/i, "").split(/\s+/);
  return partes[0].slice(0, 1).toUpperCase() + (partes[1] ? partes[1].slice(0, 1).toUpperCase() : "");
}
function salvarPreferencia(chave, valor) {
  try { localStorage.setItem("laco." + chave, valor); } catch (_) { /* navegador sem armazenamento */ }
}
function lerPreferencia(chave) {
  try { return localStorage.getItem("laco." + chave); } catch (_) { return null; }
}
function avisar(texto, erro = false) {
  if (!texto) return;
  const el = $("aviso");
  el.textContent = texto;
  el.className = "aviso-flutuante" + (erro ? " erro" : "");
  el.hidden = false;
  clearTimeout(avisar.tempo);
  avisar.tempo = setTimeout(() => { el.hidden = true; }, 5500);
}

async function chamar(caminho, opcoes = {}) {
  const resposta = await fetch(caminho, opcoes);
  let corpo = null;
  try { corpo = await resposta.json(); } catch (_) { corpo = null; }
  if (!resposta.ok) {
    if (corpo && corpo.pessoas) aplicar(corpo, true);
    throw new Error((corpo && (corpo.erro || corpo.aviso)) || `Erro ${resposta.status}`);
  }
  return corpo;
}
function postar(caminho, corpo) {
  return chamar(caminho, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo || {}) });
}

// ---------------------------------------------------------------------------
// dados -> tela
// ---------------------------------------------------------------------------
function ultimoIdPara(pessoaId) {
  if (!tela.dados) return 0;
  let maior = 0;
  for (const m of tela.dados.mensagens) {
    if (m.para === pessoaId && m.de === "laco") maior = Math.max(maior, numeroId(m.id));
  }
  return maior;
}

function aplicar(dados, silencioso = false) {
  const assinatura = JSON.stringify(dados);
  if (assinatura === tela.assinatura) return;
  tela.assinatura = assinatura;
  tela.dados = dados;
  if (!tela.iniciado) {
    for (const p of dados.pessoas) { tela.vistos[p.id] = ultimoIdPara(p.id); tela.falados[p.id] = ultimoIdPara(p.id); }
    if (!dados.pessoas.some((p) => p.id === tela.ativa)) tela.ativa = dados.familia.responsavel;
    tela.iniciado = true;
  }
  tela.vistos[tela.ativa] = ultimoIdPara(tela.ativa);
  desenhar();
  tocarNovas();
  if (dados.aviso && !silencioso) avisar(dados.aviso);
}

function desenhar() {
  desenharTopo();
  desenharPessoas();
  desenharContato();
  desenharFixada();
  const mudou = desenharConversa();
  desenharRoteiro();
  desenharPainel();
  if (mudou) {
    // rola até a última mensagem depois que a tela inteira foi montada
    requestAnimationFrame(() => { const chat = $("chat"); chat.scrollTop = chat.scrollHeight; });
  }
}

function desenharTopo() {
  const d = tela.dados;
  const selo = $("selo-ia");
  selo.textContent = d.simulado ? "IA: modo simulado" : `IA: ${d.ia}`;
  selo.classList.toggle("simulado", d.simulado);
  $("faixa-simulado").hidden = !d.simulado;
  const relogio = $("selo-relogio");
  relogio.textContent = (d.relogio_ajustado ? "Relógio da demo: " : "") + d.agora_texto;
  relogio.classList.toggle("ajustado", d.relogio_ajustado);
  $("nome-laco").textContent = `${d.familia.nome_laco} · assistente de cuidado`;
  desenharConta(d);
}

function nomeDe(id) {
  const p = tela.dados.pessoas.find((x) => x.id === id);
  return p ? `${p.artigo ? p.artigo + " " : ""}${p.nome}` : "a pessoa responsável";
}

function link(texto, href) {
  const a = document.createElement("a");
  a.href = href;
  a.textContent = texto;
  return a;
}

// Quem entrou (ou o convite para entrar) e o que só aparece na família de demonstração
function desenharConta(d) {
  const caixa = $("conta-topo");
  caixa.replaceChildren();
  if (d.vitrine) {
    caixa.append("Demonstração online · esta família fictícia é só sua e some em 3 horas");
  } else if (d.conta) {
    caixa.append(`👤 ${d.conta.nome} · `, link("Minha conta", "/conta"));
  } else {
    caixa.append("Família de demonstração · ", link("Entrar", "/entrar"), " · ", link("Criar conta", "/criar-conta"));
  }
  const demo = d.familia.demo !== false;
  $("controles-demo").hidden = !demo;
  $("botoes-relogio").hidden = !demo;
}

function desenharPessoas() {
  const nav = $("pessoas");
  nav.innerHTML = "";
  for (const p of tela.dados.pessoas) {
    const botao = document.createElement("button");
    botao.type = "button";
    botao.className = "pessoa";
    botao.setAttribute("role", "tab");
    botao.setAttribute("aria-selected", String(p.id === tela.ativa));
    const naoLidas = p.id === tela.ativa ? 0 : tela.dados.mensagens.filter(
      (m) => m.para === p.id && m.de === "laco" && numeroId(m.id) > (tela.vistos[p.id] || 0)).length;
    botao.innerHTML = `
      <span class="avatar" style="background:${CORES[p.papel] || "#666"}">${escapar(iniciais(p.nome))}</span>
      <span class="pessoa-nome">${escapar(p.nome)}</span>
      <span class="pessoa-papel">${escapar(p.papel_texto)}</span>
      ${naoLidas ? `<span class="contador" aria-label="${naoLidas} mensagens novas">${naoLidas}</span>` : ""}`;
    botao.addEventListener("click", () => trocarPessoa(p.id));
    nav.appendChild(botao);
  }
}

function trocarPessoa(id) {
  tela.ativa = id;
  tela.vistos[id] = ultimoIdPara(id);
  tela.falados[id] = ultimoIdPara(id);   // ao trocar de conversa, não lê as mensagens antigas
  if ("speechSynthesis" in window) speechSynthesis.cancel();
  tela.ultimoChat = "";
  desenhar();
  $("texto").focus();
}

function desenharConversa() {
  const d = tela.dados;
  const pessoa = d.pessoas.find((p) => p.id === tela.ativa);
  $("chat-titulo").textContent = `${pessoa.nome} conversando com o Laço`;
  $("chat-subtitulo").textContent = d.whatsapp
    ? "WhatsApp ligado: as mensagens também vão para o celular cadastrado."
    : "No produto, esta conversa acontece no WhatsApp.";
  const mensagens = d.mensagens.filter((m) => m.de === tela.ativa || m.para === tela.ativa);
  const chave = tela.ativa + ":" + mensagens.map((m) => m.id + m.bastidores.length).join(",");
  if (chave === tela.ultimoChat) return false;
  tela.ultimoChat = chave;
  const chat = $("chat");
  if (!mensagens.length) {
    chat.innerHTML = `<p class="vazio">Nenhuma mensagem ainda. Escreva, grave um áudio ou use uma frase do roteiro abaixo.</p>`;
    return true;
  }
  let html = "";
  let diaAnterior = "";
  mensagens.forEach((m, i) => {
    if (m.dia !== diaAnterior) {
      html += `<span class="dia-separador">${escapar(m.dia)}</span>`;
      diaAnterior = m.dia;
    }
    const minha = m.de === tela.ativa;
    const anterior = mensagens[i - 1];
    const proxima = mensagens[i + 1];
    // as bolhas de uma mesma resposta ficam juntas, como no WhatsApp: rótulo só na primeira, hora só na última
    const seguida = !minha && m.grupo && anterior && anterior.grupo === m.grupo;
    const continua = !minha && m.grupo && proxima && proxima.grupo === m.grupo;
    const classes = ["bolha", minha ? "minha" : m.tipo, seguida ? "seguida" : "", m.voz && !minha ? "com-voz" : ""].join(" ");
    let corpo = "";
    if (!minha && !seguida) corpo += `<span class="rotulo">${ROTULOS[m.tipo] || "Laço"}</span>`;
    if (m.audio) corpo += `<span class="audio">🎤 Áudio transcrito:</span>`;
    if (m.voz && !minha) {
      const soVoz = pessoa.contato === "voz";
      corpo += `<span class="voz"><button type="button" class="tocar" data-id="${escapar(m.id)}" aria-label="Ouvir">▶</button>
        <span class="onda"><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i></span>
        <span class="duracao">${duracaoFala(m.fala || m.texto)}</span></span>`;
      corpo += soVoz
        ? `<details class="transcricao"><summary>ver texto</summary>${formatar(m.texto)}</details>`
        : formatar(m.texto);
    } else {
      corpo += formatar(m.texto);
    }
    if (!minha && m.bastidores && m.bastidores.length) {
      corpo += `<details class="bastidores"><summary>Como o Laço pensou</summary><ol>${
        m.bastidores.map((b) => `<li>${escapar(b)}</li>`).join("")}</ol></details>`;
    }
    if (!continua) corpo += `<span class="hora">${escapar(m.hora)}</span>`;
    html += `<div class="${classes}">${corpo}</div>`;
  });
  chat.innerHTML = html;
  chat.querySelectorAll("button.tocar").forEach((botao) => botao.addEventListener("click", () => {
    const m = tela.dados.mensagens.find((x) => x.id === botao.dataset.id);
    if (m) falar(m.fala || m.texto, botao);
  }));
  chat.scrollTop = chat.scrollHeight;
  return true;
}

function desenharFixada() {
  // emergência aberta: fica fixada no topo de todas as conversas até alguém da rede dizer que foi resolvida
  const e = tela.dados.emergencia_aberta;
  const caixaFixada = $("fixada");
  if (!e) { caixaFixada.hidden = true; caixaFixada.innerHTML = ""; return; }
  const tempo = e.minutos >= 60 ? `${Math.floor(e.minutos / 60)}h${String(e.minutos % 60).padStart(2, "0")}` : `${e.minutos} min`;
  const podeResolver = tela.ativa !== e.idoso;
  caixaFixada.hidden = false;
  caixaFixada.innerHTML = `<span>📌 🚨 <strong>Emergência aberta</strong> desde ${escapar(e.desde)} (há ${escapar(tempo)}): ${escapar(e.motivo)}${e.por ? ` · relatada por ${escapar(e.por)}` : ""}. <a class="tel" href="tel:192">Ligar 192</a></span>
    ${podeResolver ? '<button type="button" class="botao pequeno" id="resolver-emergencia">✅ Já foi resolvida</button>' : "<small>A família já foi avisada.</small>"}`;
  const botao = $("resolver-emergencia");
  if (botao) botao.addEventListener("click", () => acao(botao, () => postar("/api/emergencia/resolver", { pessoa: tela.ativa })));
}

function desenharContato() {
  const pessoa = tela.dados.pessoas.find((p) => p.id === tela.ativa);
  $("contato").querySelectorAll("button").forEach((botao) => {
    botao.setAttribute("aria-pressed", String(botao.dataset.modo === pessoa.contato));
  });
}
$("contato").querySelectorAll("button").forEach((botao) => botao.addEventListener("click", () =>
  acao(botao, () => postar("/api/contato", { pessoa: tela.ativa, modo: botao.dataset.modo }))));

function proximaQuinta() {
  const [ano, mes, dia] = tela.dados.agora.slice(0, 10).split("-").map(Number);
  const data = new Date(Date.UTC(ano, mes - 1, dia));
  do { data.setUTCDate(data.getUTCDate() + 1); } while (data.getUTCDay() !== 4 || (data - Date.UTC(ano, mes - 1, dia)) < 2 * 864e5);
  return data.getUTCDate();
}

function frasesDoRoteiro(id) {
  const dia = proximaQuinta();
  const roteiro = {
    ana: [
      `Laço, a mãe tem cardiologista quinta, dia ${dia}, às duas da tarde, e precisa levar os exames de sangue. O remédio de pressão dela tá acabando. Eu não consigo levar, saio do trabalho às seis. Vê se o Júlio consegue.`,
      "É no hospital do bairro. Pode perguntar pro Júlio e procura a farmácia.",
      "sim",
      "Comprei 2 caixas de losartana de 30 comprimidos.",
      "Agora tem 50 comprimidos de losartana, perdi 12",
      "Quando temos que comprar remédio?",
      "Me manda a ficha de emergência",
      "Quero preencher a ficha",
      "Como vai ser a semana?",
      "Comprei 2 pacotes de fralda de 8.",
      "Preciso levar a mãe ao banco sexta às 10h. Vê se o Júlio consegue.",
      "Quais os contatos de emergência e o hospital 24h mais perto?",
      "Posso dar dois comprimidos em vez de um?",
      "Vai fazer calor esses dias?",
      "Me manda o resumo de hoje",
    ],
    julio: ["Levo sim.", "Levo sim, mas só consigo chegar às 14h30", "Talvez, depende do trabalho"],
    maria: ["1", "Acho que tomei", "Estou com saudade do meu neto", "Tomei só a losartana", "Estou me sentindo sozinha hoje.", "Não quero beber água",
      "Eu adorava dançar bolero com meu marido", "Me responde por áudio", "Fiz o alongamento."],
    rose: [
      "sim",
      "sim, só a losartana",
      "Dei os remédios das 8h pra ela.",
      "Tem 6 fraldas em casa.",
      "Me manda a ficha de emergência",
      "Dona Maria almoçou bem e tomou o remédio do meio-dia. Mas tá reclamando de uma dor no peito desde cedo.",
    ],
  };
  // As frases do roteiro e as respostas prontas da ficha são da família fictícia: numa família de verdade, não.
  const demo = tela.dados.familia.demo !== false;
  const ficha = tela.dados.pendencias.find((p) => p.para_id === id && p.tipo === "ficha_saude");
  const respostas = demo && ficha ? [...(RESPOSTAS_FICHA[ficha.pergunta_id] || [])] : [];
  const tipos = new Set(tela.dados.pendencias.filter((p) => p.para_id === id).map((p) => p.tipo));
  if (tipos.has("horario_atividade")) respostas.push("Pode ser 9h", "Melhor às 16h");
  if (tela.dados.emergencia_aberta && id !== tela.dados.emergencia_aberta.idoso) respostas.unshift("O SAMU chegou, ela está sendo atendida");
  if (tipos.has("atividade_hoje")) respostas.push("Fiz!", "Agora não, mais tarde", "Hoje não quero fazer exercício");
  return [...respostas, ...(demo ? (roteiro[id] || []) : [])];
}

// respostas prontas (fictícias) para cada pergunta da ficha de saúde, para a demo andar rápido
const RESPOSTAS_FICHA = {
  endereco: ["120, casa 2, perto da padaria", "Sem número"],
  diagnosticos: ["Também tem artrose no joelho", "Só esses mesmo"],
  alergias: ["Nenhuma outra", "Também tem alergia a camarão"],
  sentidos: ["Usa óculos, ouve um pouco mal e às vezes esquece as coisas", "Enxerga e ouve bem"],
  liberacao: ["Sim, o médico liberou caminhada leve", "Não sei"],
  mobilidade: ["Anda sozinha", "Anda com bengala"],
  quedas: ["Não", "Sim, caiu em março"],
  dores: ["Um pouco de dor no joelho", "Não"],
  tempo_fora: ["Aguenta umas 2 horas", "No máximo 1 hora"],
  fralda: ["Só à noite", "Não usa"],
  engolir: ["Engole bem", "Engasga com líquidos"],
  comida: ["Pouco sal e pouco açúcar", "Come de tudo"],
};

function desenharRoteiro() {
  const caixa = $("roteiro");
  caixa.innerHTML = "";
  for (const frase of frasesDoRoteiro(tela.ativa)) {
    const botao = document.createElement("button");
    botao.type = "button";
    botao.className = "sugestao";
    botao.title = "Frase do roteiro da demo (clique para colocar na caixa de texto)";
    botao.textContent = frase;
    botao.addEventListener("click", () => {
      const campo = $("texto");
      campo.value = frase;
      ajustarAltura();
      campo.focus();
    });
    caixa.appendChild(botao);
  }
}

function detalhesLocal(l) {
  const partes = [];
  if (l.telefone) partes.push(`tel. ${escapar(l.telefone)}`);
  if (l.nota !== null && l.nota !== undefined) partes.push(`nota ${String(l.nota).replace(".", ",")}${l.avaliacoes ? ` (${l.avaliacoes} avaliações)` : ""}`);
  if (l.link) partes.push(`<a href="${escapar(l.link)}" target="_blank" rel="noopener">${l.situacao ? "conferir no Google Maps" : "ver no mapa"}</a>`);
  return partes.length ? `<span class="detalhe">${partes.join(" · ")}</span>` : "";
}

function lista(id, itens, vazio, montar) {
  const el = $(id);
  el.innerHTML = itens.length ? itens.map(montar).join("") : `<li class="vazio-lista">${escapar(vazio)}</li>`;
}

function desenharPainel() {
  const d = tela.dados;
  $("painel-sub").textContent = `Laço de ${d.familia.idoso} · tudo o que foi organizado, em tempo real.`;

  lista("plano", d.plano, `Nada no plano ainda. Mande uma mensagem como ${nomeDe(d.familia.responsavel)}.`, (i) => `
    <li class="item-plano">
      <span class="titulo">${escapar(i.rotulo)} <span class="chip ${i.status}">${escapar(i.status_texto)}</span></span>
      ${i.quando ? `<span class="linha">${escapar(i.quando)}</span>` : ""}
      ${i.local ? `<span class="linha">Local: ${escapar(i.local)}</span>` : ""}
      ${i.levar.length ? `<span class="linha">Levar: ${escapar(i.levar.join(", "))}</span>` : ""}
      ${i.acompanhante ? `<span class="linha">Quem leva: ${escapar(i.acompanhante)}</span>` : ""}
      ${i.faltando.length ? `<span class="linha">Falta: ${escapar(i.faltando.join(", "))}</span>` : ""}
      ${i.duvidas.length ? `<span class="linha">Dúvidas para a consulta: ${escapar(i.duvidas.join(" · "))}</span>` : ""}
    </li>`);

  lista("pendencias", d.pendencias, "Ninguém esperando resposta.", (p) => `
    <li><span class="principal">${escapar(p.para)}</span><span class="detalhe">${escapar(p.pergunta)}</span></li>`);
  lista("fila", d.fila || [], "Nenhum aviso esperando a vez.", (f) => `
    <li><span class="principal">${escapar(f.para)} · ${escapar(f.assunto)}</span>
    <span class="detalhe">Na fila desde ${escapar(f.desde)}: ${escapar(f.motivo)}</span></li>`);

  $("calendario").innerHTML = d.calendario.map((dia) => `
    <section class="cal-dia${dia.hoje ? " hoje" : ""}">
      <h3>${escapar(dia.dia)}${dia.hoje ? " · hoje" : ""}</h3>
      ${dia.itens.length ? `<ul>${dia.itens.map((i) => `<li class="cal-${escapar(i.tipo)}"><span class="cal-hora">${escapar(i.hora || "—")}</span><span>${i.icone} ${escapar(i.texto)}</span></li>`).join("")}</ul>` : '<p class="nota">Nada marcado.</p>'}
    </section>`).join("");
  lista("agenda", d.agenda, "Sem lembretes nos próximos dias.", (l) => `
    <li><span class="principal">${escapar(l.quando)}</span><span class="detalhe">${escapar(l.texto)} · para ${escapar(l.para)}</span></li>`);

  $("endereco").textContent = d.familia.endereco
    ? `${d.familia.endereco} · CEP ${d.familia.cep}`
    : `CEP ${d.familia.cep}`;
  const locais = [...d.farmacias, ...d.servicos_saude];
  const CHIP_SITUACAO = { "24h": "ok", aberta: "ok", "24h_nome": "espera", sem_horario: "neutro", fechada: "ruim" };
  lista("locais", locais, "Buscando em segundo plano… ou peça farmácias na conversa.", (l, i) => `
    <li><span class="principal">${i === 0 && ["24h", "aberta"].includes(l.situacao) ? "⭐ " : ""}${escapar(l.nome)}${
      l.situacao ? ` <span class="chip ${CHIP_SITUACAO[l.situacao] || "neutro"}">${escapar(l.situacao_texto)}</span>`
        : (l.h24 ? ' <span class="chip ok">24h</span>' : "")}</span>
    <span class="detalhe">${escapar(l.categoria)} · ${escapar(l.distancia)}${l.endereco ? " · " + escapar(l.endereco) : ""}</span>
    ${detalhesLocal(l)}</li>`);
  $("fonte-locais").innerHTML = d.farmacias_fonte ? `Fonte: ${escapar(d.farmacias_fonte)}, em ordem para agora (24h primeiro, depois as abertas).${d.google_maps ? "" : ` Sem a chave do Google Maps, o horário vem do mapa colaborativo e pode estar desatualizado${d.farmacias_google ? `: <a href="${escapar(d.farmacias_google)}" target="_blank" rel="noopener">conferir no Google Maps</a>` : ""}.`}` : "";

  lista("doses", d.doses, "Nenhum remédio no cadastro.", (x) => {
    const classe = { confirmada: "ok", idosa_disse: "espera", lembrada: "espera", nao_tomou: "ruim", sem_confirmacao: "ruim" }[x.status] || "neutro";
    return `<li><span class="linha-chip"><span class="principal">${escapar(x.horario)} · ${escapar(x.remedios)}</span>
      <span class="chip ${classe}">${escapar(x.texto)}</span></span></li>`;
  });
  lista("estoque", d.estoque, "Sem remédios.", (r) => `
    <li><span class="linha-chip"><span class="principal">${escapar(r.nome)}${r.unidades ? " · " + escapar(r.unidades) : ""}</span>
    ${r.alerta ? '<span class="chip ruim">comprar</span>' : ""}</span>
    <span class="detalhe">${escapar(r.texto)}${r.embalagem ? ` · ${escapar(r.embalagem)}` : ""}</span></li>`);

  desenharSaida(d.saida);
  desenharFicha(d.ficha);
  desenharRelogio(d.relogio, d.familia.idoso);

  const e = d.emergencia;
  $("numeros").innerHTML = e.numeros.map((n) => `
    <span class="numero ${["CVV", "Disque 100", "Disque Saúde"].includes(n.nome) ? "calmo" : ""}" title="${escapar(n.quando)}">
      <strong>${escapar(n.numero)}</strong> ${escapar(n.nome)}</span>`).join("");
  lista("servicos24h", e.servicos, "Buscando UPA, pronto-socorro e hospitais 24h…", (l) => `
    <li><span class="principal">${escapar(l.nome)}${l.h24 ? ` <span class="chip ok">${l.h24_confirmado ? "24h" : "costuma ser 24h"}</span>` : ""}${l.cardiologia ? ' <span class="chip neutro">cardiologia</span>' : ""}</span>
    <span class="detalhe">${escapar(l.categoria)} · ${escapar(l.distancia)} · ${escapar(l.endereco)}</span>
    <span class="detalhe">${l.telefone ? `<a class="tel" href="tel:${escapar(l.telefone.replace(/\D/g, ""))}">📞 ${escapar(l.telefone)}</a> · ` : ""}<a href="${escapar(l.rota)}" target="_blank" rel="noopener">🗺️ como chegar</a></span></li>`);
  $("ficha").innerHTML = formatar(e.ficha_visual);
  $("endereco-casa").innerHTML = `🏠 ${escapar(e.endereco_casa)}${e.falta_numero ? ' <span class="chip ruim">falta o número da casa</span>' : ""}`;

  const at = $("atividade");
  if (d.plano_atividade) {
    const p = d.plano_atividade;
    at.innerHTML = `<p class="detalhe-forte">${p.nivel === "leve" ? "Plano leve (até o médico liberar algo mais)" : "Plano liberado pelo médico"} · ${p.minutos} min na semana · todo dia às ${escapar(p.horario)}${p.hoje ? ` · ${escapar(p.hoje)}` : ""}</p>
      <ul class="dias-atividade">${p.dias.map((x) => `<li class="${x.hoje ? "hoje" : ""}"><span class="dia">${escapar(x.dia.split("-")[0])}</span><span>${escapar(x.atividades.join(" + "))}</span></li>`).join("")}</ul>
      <p class="nota">${escapar(p.parar)}</p><p class="nota">${escapar(p.aviso)}</p>`;
  } else {
    const t = d.triagem;
    const respostas = [t.liberacao, t.mobilidade, t.quedas].filter(Boolean);
    at.innerHTML = `<p class="nota">${t.pendente ? "Esperando a ficha de saúde: o plano sai depois das perguntas de movimento (liberação do médico, como anda, quedas e dores)." : "O plano sai depois das perguntas de movimento da ficha de saúde. O Laço pergunta uma coisa por vez, na conversa."}</p>
      ${respostas.length ? `<p class="nota">Já sabemos: ${escapar(respostas.join(", "))}.</p>` : ""}`;
  }

  $("rotina-ativa").checked = d.rotina.ativa;
  $("nota-rotina").textContent = d.rotina.ativa
    ? `Lembretes, cobranças a cada ${d.rotina.intervalo} min, água no calor e conversas saem sozinhos no horário.`
    : "Rotina desligada: só os botões abaixo mandam mensagens.";

  lista("clima", d.clima, "Sem previsão ainda. Clique em atualizar.", (c) => `
    <li><span class="principal">${escapar(c.dia)}${c.max !== null ? ` · ${c.min}° a ${c.max}°` : ""}</span>
    <span class="detalhe">${[c.sensacao_max !== null ? `Sensação de até ${c.sensacao_max}°` : "", c.uv ? escapar(c.uv) : ""].filter(Boolean).join(" · ")}</span>
    ${c.feriado ? `<span class="chip">Feriado: ${escapar(c.feriado)}</span>` : ""}
    ${c.uv_alto ? `<span class="chip alerta">Sol forte: atividade só antes das 10h ou depois das 16h</span>` : ""}
    ${c.alertas.map((a) => `<span class="chip alerta">Alerta: ${escapar(a.split(":")[0])}</span>`).join("")}</li>`);
  const ar = d.ar ? ` Ar agora: ${d.ar.texto}${d.ar.ruim ? " (atividade dentro de casa)" : ""}.` : "";
  const proximo = (d.feriados || [])[0];
  const feriado = proximo ? ` Próximo feriado: ${proximo.dia} (${proximo.nome}).` : "";
  $("nota-clima").textContent = `Open-Meteo (tempo, UV e qualidade do ar) e BrasilAPI (feriados). Alerta de calor a partir de ${d.limites_clima.calor}° de sensação; frio até ${d.limites_clima.frio}°.${ar}${feriado}`;

  const tipos = { remedio_tomado: "Remédio confirmado", remedio_nao_tomado: "Remédio não tomado", remedio_disse: "Disse que tomou",
    relato: "Rotina", sintoma: "Queixa", alerta: "Alerta", bem_estar: "Humor", atividade: "Atividade", compra: "Compra",
    recusa: "Recusou", perda: "Perda no estoque" };
  lista("diario", d.diario, "Nada registrado hoje.", (r) => `
    <li><span class="principal">${escapar(r.hora)} · ${escapar(tipos[r.tipo] || r.tipo)}</span>
    <span class="detalhe">${escapar(r.texto)} (${escapar(r.por)})</span></li>`);

  const ajudantes = d.pessoas.filter((p) => p.papel === "responsavel" || p.papel === "rede");
  const maior = Math.max(1, ...ajudantes.map((p) => p.tarefas));
  lista("placar", ajudantes, "", (p) => `
    <li><span>${escapar(p.nome)}</span><span class="barra"><span style="width:${(p.tarefas / maior) * 100}%"></span></span><strong>${p.tarefas}</strong></li>`);

  const relogio = $("relogio");
  if (document.activeElement !== relogio) relogio.value = d.agora;
  const cep = $("cep");
  if (document.activeElement !== cep) cep.value = d.familia.cep;
  for (const [id, campo] of [["numero-casa", "numero"], ["complemento-casa", "complemento"], ["referencia-casa", "referencia"]]) {
    if (document.activeElement !== $(id)) $(id).value = d.familia[campo] || "";
  }
  if ($("modal-emergencia").open) $("emergencia-ficha").innerHTML = formatar(e.ficha_visual);
}

function graficoFc(serie, limites) {
  // linha dos batimentos das últimas 24h, com a faixa entre os limites (desenhada pelo próprio navegador, em SVG)
  if (!serie || serie.length < 2) return "";
  const w = 300, h = 70, m = 6;
  const valores = serie.map((p) => p.valor);
  const lo = Math.min(limites.fc_min - 5, ...valores), hi = Math.max(limites.fc_max + 5, ...valores);
  const x = (i) => m + (i * (w - 2 * m)) / (serie.length - 1);
  const y = (v) => h - m - ((v - lo) * (h - 2 * m)) / (hi - lo);
  const pontos = serie.map((p, i) => `${x(i).toFixed(1)},${y(p.valor).toFixed(1)}`).join(" ");
  const ultimo = serie[serie.length - 1];
  return `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="Batimentos nas últimas 24 horas">
    <rect x="${m}" y="${y(limites.fc_max).toFixed(1)}" width="${w - 2 * m}" height="${(y(limites.fc_min) - y(limites.fc_max)).toFixed(1)}" class="faixa"/>
    <polyline points="${pontos}" class="linha"/>
    <circle cx="${x(serie.length - 1).toFixed(1)}" cy="${y(ultimo.valor).toFixed(1)}" r="3" class="ponto"/>
  </svg><span class="legenda">Batimentos nas últimas 24h · faixa verde = dentro do limite</span>`;
}

function desenharRelogio(r, idoso) {
  if (!r) return;
  const estado = !r.conectado ? "nenhum relógio conectado"
    : [r.ultimo_contato && `último sinal ${r.ultimo_contato}`, r.bateria != null && `bateria ${r.bateria}%`,
       r.no_pulso === false && "fora do pulso"].filter(Boolean).join(" · ");
  $("relogio-titulo").textContent = `Relógio de ${idoso}`;
  $("relogio-estado").textContent = estado[0].toUpperCase() + estado.slice(1) + ".";
  const queda = $("relogio-queda");
  clearInterval(tela.contagemQueda);
  if (r.queda) {
    const fim = Date.now() + r.queda.segundos * 1000;
    const mostrar = () => {
      const falta = Math.max(0, Math.round((fim - Date.now()) / 1000));
      queda.textContent = falta > 0
        ? `⌚ Possível queda às ${r.queda.desde}. Esperando ${idoso} responder: ${falta} s para avisar a família.`
        : `⌚ Possível queda às ${r.queda.desde}. Sem resposta: avisando a família…`;
    };
    mostrar();
    tela.contagemQueda = setInterval(mostrar, 1000);
    queda.hidden = false;
  } else {
    queda.hidden = true;
  }
  const lim = r.limites;
  const fora = (tipo, v) => tipo === "fc" ? (v.repouso && (v.valor > lim.fc_max || v.valor < lim.fc_min)) : v.valor < lim.spo2_min;
  const bloco = (tipo, nome, unidade) => {
    const v = r[tipo];
    if (!v) return `<div class="sinal vazio"><span class="nome">${nome}</span><span class="valor">—</span></div>`;
    return `<div class="sinal ${fora(tipo, v) ? "fora" : ""}"><span class="nome">${nome}</span>
      <span class="valor">${v.valor}<small>${unidade}</small></span><span class="quando">${escapar(v.dia)}, ${escapar(v.hora)}</span></div>`;
  };
  $("relogio-sinais").innerHTML = bloco("fc", "Batimentos", " bpm") + bloco("spo2", "Oxigenação", "%");
  $("relogio-grafico").innerHTML = graficoFc(r.serie_fc, lim);
  $("relogio-limites").textContent = `Limites (${lim.definido_por === "médico" ? "definidos pelo médico" : "padrão do Laço, até o médico definir"}): `
    + `batimentos em repouso de ${lim.fc_min} a ${lim.fc_max} bpm · oxigenação a partir de ${lim.spo2_min}%.`
    + (r.rota_real ? " Relógio de verdade: ligado (token no .env)." : "");
}

function desenharSaida(s) {
  const caixa = $("saida");
  if (!s) {
    caixa.innerHTML = `<p class="nota">Nenhuma consulta ou exame marcado. Quando houver, o Laço planeja a hora de sair, o que levar e se dá para passar na farmácia na volta.</p>`;
    return;
  }
  const linhas = [];
  if (s.sair) linhas.push(`<li><span class="principal">Sair às ${escapar(s.sair)}</span><span class="detalhe">${escapar(s.caminho)}${s.quem ? " · com " + escapar(s.quem) : " · falta combinar quem leva"}</span></li>`);
  linhas.push(`<li><span class="linha-chip"><span class="principal">Fora de casa: cerca de ${escapar(s.tempo_fora)}</span>${s.passa_do_limite ? '<span class="chip espera">mais do que ela aguenta</span>' : ""}</span>${s.limite ? `<span class="detalhe">Pela ficha, aguenta cerca de ${escapar(s.limite)}.</span>` : ""}</li>`);
  for (const p of s.paradas) linhas.push(`<li><span class="principal">Aproveitar a saída</span><span class="detalhe">${escapar(p)}</span></li>`);
  if (s.antes.length) linhas.push(`<li><span class="principal">Comprar antes (não dá para esperar a saída)</span>${s.antes.map((a) => `<span class="detalhe">${escapar(a)}</span>`).join("")}</li>`);
  caixa.innerHTML = `
    <p class="detalhe-forte">${escapar(s.titulo)} · ${escapar(s.quando)}${s.local ? " · " + escapar(s.local) : ""}</p>
    <ul class="lista-simples">${linhas.join("")}</ul>
    <details class="ficha"><summary>O que levar (${s.levar.length})</summary><ul class="lista-pontos">${s.levar.map((x) => `<li>${escapar(x)}</li>`).join("")}</ul></details>
    <details class="ficha"><summary>Cuidados na saída</summary><ul class="lista-pontos">${s.cuidados.map((x) => `<li>${escapar(x)}</li>`).join("")}</ul></details>`;
}

function desenharFicha(f) {
  $("ficha-saude").innerHTML = f.linhas.map((l) => `<div><dt>${escapar(l.rotulo)}</dt><dd>${escapar(l.valor)}</dd></div>`).join("");
  $("ficha-falta").textContent = f.completa
    ? "Ficha completa."
    : `${f.pendente ? "Esperando resposta (o Laço pergunta uma coisa por vez, na conversa). " : "Para continuar, escreva \"quero preencher a ficha\". "}Falta: ${f.falta.join("; ")}.`;
  $("ficha-pontos-titulo").textContent = `Pontos de atenção (${f.pontos.length})`;
  $("ficha-pontos").innerHTML = f.pontos.map((p) => `<li>${escapar(p)}</li>`).join("");
  $("ficha-aviso").textContent = f.aviso;
}

// ---------------------------------------------------------------------------
// enviar mensagens
// ---------------------------------------------------------------------------
function mostrarPensando(ligado, texto) {
  $("pensando").hidden = !ligado;
  if (texto) $("pensando-texto").textContent = texto;
  $("botao-enviar").disabled = ligado;
  $("botao-gravar").disabled = ligado;
}

async function enviar(texto, audio, nomeArquivo) {
  if (tela.enviando) return;
  const formulario = new FormData();
  formulario.append("remetente", tela.ativa);
  if (texto) formulario.append("texto", texto);
  if (audio) formulario.append("audio", audio, nomeArquivo || "audio.wav");
  tela.enviando = true;
  mostrarPensando(true, audio ? "O Laço está ouvindo o áudio…" : "O Laço está organizando…");
  const chat = $("chat");
  const provisoria = document.createElement("div");
  provisoria.className = "bolha minha";
  provisoria.innerHTML = audio ? `<span class="audio">Áudio enviado</span>` : formatar(texto);
  chat.querySelector(".vazio")?.remove();
  chat.appendChild(provisoria);
  chat.scrollTop = chat.scrollHeight;
  try {
    const dados = await chamar("/api/mensagem", { method: "POST", body: formulario });
    tela.ultimoChat = "";
    aplicar(dados);
  } catch (erro) {
    provisoria.remove();
    avisar(erro.message, true);
  } finally {
    tela.enviando = false;
    mostrarPensando(false);
  }
}

function ajustarAltura() {
  const campo = $("texto");
  campo.style.height = "auto";
  campo.style.height = Math.min(campo.scrollHeight, 140) + "px";
}

$("form-mensagem").addEventListener("submit", (evento) => {
  evento.preventDefault();
  if (tela.gravador) { pararGravacao(true); return; }
  const campo = $("texto");
  const texto = campo.value.trim();
  if (!texto) return;
  campo.value = "";
  ajustarAltura();
  enviar(texto);
});
$("texto").addEventListener("input", ajustarAltura);
$("texto").addEventListener("keydown", (evento) => {
  if (evento.key === "Enter" && !evento.shiftKey) {
    evento.preventDefault();
    $("form-mensagem").requestSubmit();
  }
});

$("arquivo-audio").addEventListener("change", (evento) => {
  const arquivo = evento.target.files[0];
  evento.target.value = "";
  if (arquivo) enviar("", arquivo, arquivo.name);
});

// ---------------------------------------------------------------------------
// gravar áudio no navegador (vira um arquivo WAV, que Gemini e OpenAI aceitam)
// ---------------------------------------------------------------------------
async function iniciarGravacao() {
  if (!navigator.mediaDevices || !window.AudioContext && !window.webkitAudioContext) {
    avisar("Este navegador não grava áudio. Use o clipe para enviar um arquivo.", true);
    return;
  }
  let fluxo;
  try {
    fluxo = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (_) {
    avisar("Não tenho permissão para usar o microfone. Libere no navegador (abra pelo endereço localhost).", true);
    return;
  }
  const Contexto = window.AudioContext || window.webkitAudioContext;
  const contexto = new Contexto();
  const fonte = contexto.createMediaStreamSource(fluxo);
  const processador = contexto.createScriptProcessor(4096, 1, 1);
  const partes = [];
  processador.onaudioprocess = (e) => partes.push(new Float32Array(e.inputBuffer.getChannelData(0)));
  fonte.connect(processador);
  processador.connect(contexto.destination);
  tela.gravador = { fluxo, contexto, fonte, processador, partes, taxa: contexto.sampleRate, inicio: Date.now() };
  $("botao-gravar").classList.add("gravando-ativo");
  $("botao-gravar").setAttribute("aria-label", "Parar e enviar o áudio");
  $("gravando").hidden = false;
  $("texto").hidden = true;
  tela.gravador.relogio = setInterval(() => {
    const segundos = Math.floor((Date.now() - tela.gravador.inicio) / 1000);
    $("tempo-gravacao").textContent = `${Math.floor(segundos / 60)}:${String(segundos % 60).padStart(2, "0")}`;
    if (segundos >= 90) pararGravacao(true);
  }, 250);
}

function pararGravacao(enviarAudio) {
  const g = tela.gravador;
  if (!g) return;
  tela.gravador = null;
  clearInterval(g.relogio);
  g.processador.disconnect();
  g.fonte.disconnect();
  g.fluxo.getTracks().forEach((t) => t.stop());
  g.contexto.close();
  $("botao-gravar").classList.remove("gravando-ativo");
  $("botao-gravar").setAttribute("aria-label", "Gravar áudio");
  $("gravando").hidden = true;
  $("texto").hidden = false;
  $("tempo-gravacao").textContent = "0:00";
  if (!enviarAudio) return;
  const total = g.partes.reduce((soma, p) => soma + p.length, 0);
  if (total < g.taxa * 0.5) { avisar("Áudio curto demais. Segure um pouco mais.", true); return; }
  const amostras = new Float32Array(total);
  let posicao = 0;
  for (const p of g.partes) { amostras.set(p, posicao); posicao += p.length; }
  enviar("", codificarWav(reduzir(amostras, g.taxa, 16000), 16000), "audio.wav");
}

function reduzir(amostras, taxaOriginal, taxaNova) {
  if (taxaNova >= taxaOriginal) return amostras;
  const razao = taxaOriginal / taxaNova;
  const tamanho = Math.floor(amostras.length / razao);
  const saida = new Float32Array(tamanho);
  for (let i = 0; i < tamanho; i++) {
    const inicio = Math.floor(i * razao);
    const fim = Math.min(Math.floor((i + 1) * razao), amostras.length);
    let soma = 0;
    for (let j = inicio; j < fim; j++) soma += amostras[j];
    saida[i] = fim > inicio ? soma / (fim - inicio) : 0;
  }
  return saida;
}

function codificarWav(amostras, taxa) {
  const buffer = new ArrayBuffer(44 + amostras.length * 2);
  const v = new DataView(buffer);
  const escrever = (pos, texto) => { for (let i = 0; i < texto.length; i++) v.setUint8(pos + i, texto.charCodeAt(i)); };
  escrever(0, "RIFF"); v.setUint32(4, 36 + amostras.length * 2, true); escrever(8, "WAVE");
  escrever(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, taxa, true); v.setUint32(28, taxa * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  escrever(36, "data"); v.setUint32(40, amostras.length * 2, true);
  let pos = 44;
  for (let i = 0; i < amostras.length; i++, pos += 2) {
    const s = Math.max(-1, Math.min(1, amostras[i]));
    v.setInt16(pos, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return new Blob([v], { type: "audio/wav" });
}

$("botao-gravar").addEventListener("click", () => {
  if (tela.gravador) pararGravacao(true);
  else iniciarGravacao();
});
$("cancelar-gravacao").addEventListener("click", () => pararGravacao(false));

// ---------------------------------------------------------------------------
// controles da demonstração
// ---------------------------------------------------------------------------
async function acao(botao, promessa, sucesso) {
  botao.disabled = true;
  try {
    const dados = await promessa();
    tela.ultimoChat = "";
    aplicar(dados);
    if (sucesso && !dados.aviso) avisar(sucesso);
  } catch (erro) {
    avisar(erro.message, true);
  } finally {
    botao.disabled = false;
  }
}

$("botao-lembrete").addEventListener("click", (e) => acao(e.currentTarget, () => postar("/api/lembrete", { horario: "08:00" }),
  "Lembrete enviado. Veja a conversa da idosa."));
$("botao-sem-resposta").addEventListener("click", (e) => acao(e.currentTarget, () => postar("/api/sem-resposta"),
  "Aviso enviado para a responsável."));
$("botao-resumo").addEventListener("click", (e) => acao(e.currentTarget, () => postar("/api/resumo"),
  "Resumo enviado para a responsável."));
$("botao-clima").addEventListener("click", (e) => acao(e.currentTarget, () => postar("/api/clima")));
$("botoes-relogio").querySelectorAll("button").forEach((botao) => botao.addEventListener("click", (e) =>
  acao(e.currentTarget, () => postar("/api/simular-relogio", { acao: botao.dataset.acao }))));
$("botao-mapas").addEventListener("click", (e) => acao(e.currentTarget, () => postar("/api/atualizar-mapas")));
$("botao-avancar").addEventListener("click", (e) => acao(e.currentTarget, () => postar("/api/avancar", { minutos: 30 })));
$("rotina-ativa").addEventListener("change", (e) => acao(e.currentTarget, () => postar("/api/rotina", { ativa: e.currentTarget.checked })));
$("botao-cep").addEventListener("click", (e) => acao(e.currentTarget, () => postar("/api/cep", { cep: $("cep").value })));
$("botao-endereco").addEventListener("click", (e) => acao(e.currentTarget, () => postar("/api/endereco", {
  numero: $("numero-casa").value, complemento: $("complemento-casa").value, referencia: $("referencia-casa").value })));

// ---------------------------------------------------------------------------
// emergência: ligar 192 com um toque e achar o pronto-socorro mais perto de onde a pessoa está
// ---------------------------------------------------------------------------
$("botao-emergencia").addEventListener("click", () => {
  const e = tela.dados.emergencia;
  $("emergencia-ficha").innerHTML = formatar(e.ficha_visual);
  $("emergencia-locais").innerHTML = "";
  $("emergencia-status").textContent = "O Laço usa a sua localização só agora (não guarda) e avisa a família com o link do mapa.";
  $("modal-emergencia").showModal();
});
$("fechar-emergencia").addEventListener("click", () => $("modal-emergencia").close());
$("copiar-ficha").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText(tela.dados.emergencia.ficha_visual.replace(/\*/g, "")); avisar("Ficha copiada."); }
  catch (_) { avisar("Não consegui copiar. Selecione o texto e copie.", true); }
});
function mostrarLocaisEmergencia() {
  // os serviços que o Laço acabou de mandar na conversa (a última resposta de emergência)
  const ultimas = tela.dados.mensagens.filter((m) => m.de === "laco" && m.para === tela.ativa && m.tipo === "urgencia");
  const locais = ultimas.reverse().find((m) => m.texto.includes("🏥"));
  $("emergencia-locais").innerHTML = locais ? `<div class="bolha urgencia">${formatar(locais.texto)}</div>` : "";
}
async function emergenciaAqui(posicao) {
  const corpo = { remetente: tela.ativa };
  if (posicao) Object.assign(corpo, { lat: posicao.coords.latitude, lon: posicao.coords.longitude, precisao: posicao.coords.accuracy });
  $("emergencia-status").textContent = posicao
    ? "Procurando o pronto-socorro mais perto de você… (se for grave, ligue 192 enquanto isso)"
    : "Não consegui a sua localização: vou mostrar os mais perto da casa e avisar a família.";
  try {
    const dados = await postar("/api/emergencia", corpo);
    tela.ultimoChat = "";
    aplicar(dados, true);
    mostrarLocaisEmergencia();
    $("emergencia-status").textContent = "Pronto: a família foi avisada. Os serviços também estão na conversa.";
  } catch (erro) {
    $("emergencia-status").textContent = erro.message + " Ligue 192.";
  } finally {
    $("botao-perto-de-mim").disabled = false;
  }
}
$("botao-perto-de-mim").addEventListener("click", () => {
  $("botao-perto-de-mim").disabled = true;
  if (!navigator.geolocation) { emergenciaAqui(null); return; }
  $("emergencia-status").textContent = "Pegando a sua localização… (o navegador pode pedir permissão)";
  navigator.geolocation.getCurrentPosition((p) => emergenciaAqui(p), () => emergenciaAqui(null),
    { enableHighAccuracy: true, timeout: 12000, maximumAge: 60000 });
});
$("aplicar-relogio").addEventListener("click", (e) => acao(e.currentTarget, () => postar("/api/relogio", { quando: $("relogio").value }),
  "Relógio da demo ajustado."));
$("relogio-real").addEventListener("click", (e) => acao(e.currentTarget, () => postar("/api/relogio", { real: true }),
  "Voltamos para a hora real."));

$("botao-reiniciar").addEventListener("click", (evento) => {
  const botao = evento.currentTarget;
  if (!botao.classList.contains("confirmar")) {
    botao.classList.add("confirmar");
    botao.textContent = "Clique de novo para apagar tudo";
    setTimeout(() => { botao.classList.remove("confirmar"); botao.textContent = "Reiniciar demo"; }, 3500);
    return;
  }
  botao.classList.remove("confirmar");
  botao.textContent = "Reiniciar demo";
  tela.iniciado = false;
  acao(botao, () => postar("/api/reiniciar"), "Demo reiniciada.");
});

const chaveBastidores = $("mostrar-bastidores");
chaveBastidores.checked = lerPreferencia("bastidores") === "1";
document.body.classList.toggle("com-bastidores", chaveBastidores.checked);
chaveBastidores.addEventListener("change", () => {
  document.body.classList.toggle("com-bastidores", chaveBastidores.checked);
  salvarPreferencia("bastidores", chaveBastidores.checked ? "1" : "0");
  const chat = $("chat");
  chat.scrollTop = chat.scrollHeight;  // as mensagens ficaram mais altas: volta para a última
});

// ---------------------------------------------------------------------------
// começar e atualizar de tempos em tempos (para ver o que chega de outras pessoas)
// ---------------------------------------------------------------------------
async function atualizar() {
  // Uma pergunta por vez: se a anterior ainda não voltou, espera a próxima rodada
  if (tela.enviando || tela.atualizando || document.hidden) return;
  tela.atualizando = true;
  try {
    aplicar(await chamar("/api/estado"), true);
  } catch (_) { /* servidor ocupado ou fora do ar: tenta de novo depois */ }
  finally { tela.atualizando = false; }
}

atualizar();
setInterval(atualizar, 4000);

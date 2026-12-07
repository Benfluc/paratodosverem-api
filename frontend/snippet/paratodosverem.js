/*!
 * ParaTodosVerem — preenche automaticamente o texto alternativo das imagens sem "alt".
 *
 * Uso:
 *   <script src="https://SUA-API/demo/snippet/paratodosverem.js"
 *           data-api="https://SUA-API"
 *           data-key="SUA_CHAVE_OPCIONAL"
 *           data-idioma="pt-BR" defer></script>
 *
 * Regras:
 *   - Só mexe em <img> SEM o atributo alt. alt="" significa "decorativa" e é respeitado.
 *   - <img data-ptv-ignorar> nunca é alterada.
 *   - <img data-ptv-legenda> recebe também uma legenda visível #ParaTodosVerem logo abaixo.
 *   - Imagens adicionadas depois (carrosséis, rolagem infinita) também são tratadas.
 *   - Resultados ficam guardados na sessão do navegador para não repetir chamadas.
 */
(function () {
  "use strict";

  var script = document.currentScript;
  if (!script) return;
  // Sem data-api, usa o próprio servidor de onde o script foi carregado
  var API = (script.getAttribute("data-api") || new URL(script.src, location.href).origin).replace(/\/$/, "");
  var CHAVE = script.getAttribute("data-key") || "";
  var IDIOMA = script.getAttribute("data-idioma") || document.documentElement.lang || "pt-BR";
  var MAX_SIMULTANEAS = 2;
  var TAMANHO_MINIMO = 48; // ignora ícones e pixels de rastreamento
  if (!API) { console.warn("[ParaTodosVerem] defina data-api no <script>."); return; }

  var fila = [], ativas = 0, vistas = new WeakSet();

  function lerCache(chave) {
    try { return JSON.parse(sessionStorage.getItem("ptv:" + chave) || "null"); } catch (e) { return null; }
  }
  function gravarCache(chave, valor) {
    try { sessionStorage.setItem("ptv:" + chave, JSON.stringify(valor)); } catch (e) { /* cota cheia ou bloqueado */ }
  }

  function contextoDe(img) {
    var figura = img.closest("figure");
    var legenda = figura && figura.querySelector("figcaption");
    if (legenda && legenda.textContent.trim()) return legenda.textContent.trim().slice(0, 500);
    var secao = img.closest("article, section, main") || document.body;
    var titulo = secao.querySelector("h1, h2, h3");
    var partes = [document.title];
    if (titulo) partes.push(titulo.textContent.trim());
    if (img.title) partes.push(img.title);
    return partes.filter(Boolean).join(" — ").slice(0, 500);
  }

  function aplicar(img, dados) {
    if (img.hasAttribute("alt")) return; // alguém definiu nesse meio-tempo
    img.setAttribute("alt", dados.decorativa ? "" : dados.alt);
    img.setAttribute("data-ptv-gerado", "true");
    if (img.hasAttribute("data-ptv-legenda") && !dados.decorativa && dados.descricao_longa) {
      var p = document.createElement("p");
      p.className = "ptv-legenda";
      p.textContent = dados.descricao_longa.indexOf("#ParaTodosVerem") === -1
        ? "#ParaTodosVerem: " + dados.descricao_longa
        : dados.descricao_longa;
      img.insertAdjacentElement("afterend", p);
    }
  }

  function processar(img) {
    var src = img.currentSrc || img.src;
    var chave = IDIOMA + "|" + src;
    var salvo = lerCache(chave);
    if (salvo) { aplicar(img, salvo); return proximo(); }

    var corpo = new FormData();
    corpo.append("image_url", src);
    corpo.append("contexto", contextoDe(img));
    corpo.append("idioma", IDIOMA);
    var cabecalhos = CHAVE ? { "X-API-Key": CHAVE } : {};

    ativas++;
    fetch(API + "/v1/describe", { method: "POST", body: corpo, headers: cabecalhos })
      .then(function (r) { return r.ok ? r.json() : Promise.reject(r.status); })
      .then(function (dados) { gravarCache(chave, dados); aplicar(img, dados); })
      .catch(function (erro) { console.warn("[ParaTodosVerem] falhou para", src, erro); })
      .then(function () { ativas--; proximo(); });
  }

  function proximo() {
    while (ativas < MAX_SIMULTANEAS && fila.length) processar(fila.shift());
  }

  function elegivel(img) {
    if (vistas.has(img) || img.hasAttribute("alt") || img.hasAttribute("data-ptv-ignorar")) return false;
    var src = img.currentSrc || img.src;
    if (!src || src.indexOf("data:") === 0 || src.indexOf("blob:") === 0) return false;
    return true;
  }

  function enfileirar(img) {
    if (!elegivel(img)) return;
    var tentar = function () {
      if (!elegivel(img)) return;
      if (img.naturalWidth && img.naturalWidth < TAMANHO_MINIMO && img.naturalHeight < TAMANHO_MINIMO) return;
      vistas.add(img);
      fila.push(img);
      proximo();
    };
    if (img.complete) tentar(); else img.addEventListener("load", tentar, { once: true });
  }

  // Só descreve imagens quando se aproximam da tela: economiza cota em páginas longas
  var observador = "IntersectionObserver" in window
    ? new IntersectionObserver(function (entradas) {
        entradas.forEach(function (e) {
          if (e.isIntersecting) { observador.unobserve(e.target); enfileirar(e.target); }
        });
      }, { rootMargin: "400px" })
    : null;

  function observar(img) { observador ? observador.observe(img) : enfileirar(img); }
  function varrer(raiz) {
    if (raiz.tagName === "IMG") return observar(raiz);
    if (raiz.querySelectorAll) Array.prototype.forEach.call(raiz.querySelectorAll("img:not([alt])"), observar);
  }

  function iniciar() {
    varrer(document);
    new MutationObserver(function (mudancas) {
      mudancas.forEach(function (m) { Array.prototype.forEach.call(m.addedNodes, varrer); });
    }).observe(document.body, { childList: true, subtree: true });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", iniciar);
  else iniciar();
})();

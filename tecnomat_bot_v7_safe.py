import logging
import os
import asyncio
import requests
import re
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

# ============================================================
# TECNOMAT BOT v7 - Il Commesso AI
# ============================================================

TOKEN = os.environ.get("TELEGRAM_TOKEN")
TYPESENSE_URL = "https://eap1gtvsjbd4xhiyp.a1.typesense.net:443/multi_search"
TYPESENSE_KEY = "BB2uGetxL9CCej15O4hdDoXJav6pT8lW"
COLLECTION = "tm_prod_products_1_100"
CLAUDE_KEY = os.environ.get("CLAUDE_API_KEY")

logging.basicConfig(level=logging.INFO)


def chiedi_ai(messaggi, max_tokens=600):
    try:
        resp = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "Content-Type": "application/json",
                "x-api-key": CLAUDE_KEY,
                "anthropic-version": "2023-06-01"
            },
            json={
                "model": "claude-haiku-4-5-20251001",
                "max_tokens": max_tokens,
                "system": """Sei Marco, un commesso esperto di Tecnomat con 15 anni di esperienza.
Conosci perfettamente tutti i materiali edili, idraulica, ferramenta, elettrica.
Quando un cliente ti chiede qualcosa, lo aiuti a trovare ESATTAMENTE quello che cerca.
Rispondi in italiano, in modo pratico e diretto come farebbe un vero commesso.""",
                "messages": messaggi
            },
            timeout=20
        )
        return resp.json()["content"][0]["text"].strip()
    except Exception as e:
        print(f"Errore AI: {e}")
        return None


def estrai_query(risposta_ai):
    """Estrae le keyword di ricerca dalla risposta AI"""
    match = re.search(r'CERCA:\s*(.+)', risposta_ai)
    if match:
        return match.group(1).strip()
    return None


def cerca_typesense_multi(queries, per_page=20):
    """Cerca con più query e raccoglie risultati unici"""
    headers = {"Content-Type": "application/json", "X-TYPESENSE-API-KEY": TYPESENSE_KEY}
    
    tutti = []
    visti = set()
    
    for query in queries:
        payload = {"searches": [{"collection": COLLECTION, "q": query, "query_by": "name,sku,brand,categories", "sort_by": "price.EUR.default:asc,_eval(in_stock:true):desc", "per_page": per_page, "page": 1}]}
        try:
            resp = requests.post(TYPESENSE_URL, json=payload, headers=headers, timeout=10)
            hits = resp.json()["results"][0].get("hits", [])
            found = resp.json()["results"][0].get("found", 0)
            print(f"🔍 '{query}' → {found} trovati")
            for h in hits:
                doc = h["document"]
                if doc.get("sku") not in visti:
                    visti.add(doc.get("sku"))
                    tutti.append(formatta_prodotto(doc))
        except Exception as e:
            print(f"Errore: {e}")
    
    return tutti


def formatta_prodotto(doc):
    prezzo = "N/D"
    prezzo_num = None
    try:
        val = doc.get("price", {}).get("EUR", {}).get("default")
        if val:
            prezzo_num = float(val)
            prezzo = f"€ {prezzo_num:.2f}"
    except:
        pass
    return {
        "nome": doc.get("name", "N/D"),
        "sku": doc.get("sku", "N/D"),
        "brand": doc.get("brand", ""),
        "prezzo": prezzo,
        "prezzo_num": prezzo_num,
        "stock": "disponibile" if doc.get("in_stock") else "non disponibile",
        "url": doc.get("url", ""),
        "immagine": doc.get("image", ""),
        "categoria": doc.get("categories_without_path", [""])[0] if doc.get("categories_without_path") else ""
    }


def commesso_risponde(domanda_cliente, prodotti):
    """Il commesso AI ragiona sui prodotti e risponde come un vero esperto"""
    
    lista = "\n".join([
        f"{i+1}. {p['nome']} | Brand:{p['brand']} | {p['prezzo']} | {p['stock']} | SKU:{p['sku']}"
        for i, p in enumerate(prodotti[:30])
    ])
    
    risposta = chiedi_ai([
        {
            "role": "user",
            "content": f"""Un cliente mi chiede: "{domanda_cliente}"

Ho trovato questi prodotti nel catalogo:
{lista}

Rispondimi esattamente come farebbe un commesso esperto:
1. Seleziona i prodotti PERTINENTI alla richiesta (ignora tutto il resto)
2. Se chiede "il più economico" → dai 1 solo prodotto col prezzo più basso tra i pertinenti
3. Se chiede "una lista" → dai i migliori 3-5 tra i pertinenti  
4. Se nessun prodotto è pertinente → dimmelo chiaramente

Formato risposta:
- Prima una riga di testo naturale come direbbe un commesso (es. "Certo! La porta blindata più economica che abbiamo è questa:")
- Poi i numeri dei prodotti selezionati separati da virgola: PRODOTTI: 1,3,5
- Se nessuno pertinente scrivi: PRODOTTI: NESSUNO"""
        }
    ], max_tokens=300)
    
    return risposta


def is_sku(query):
    q = query.strip()
    return bool(re.match(r'^[A-Z0-9\-\.\/]{3,20}$', q.upper())) and ' ' not in q


def cerca_per_sku(sku):
    headers = {"Content-Type": "application/json", "X-TYPESENSE-API-KEY": TYPESENSE_KEY}
    payload = {"searches": [{"collection": COLLECTION, "q": sku, "query_by": "sku,ean_codes", "per_page": 1}]}
    try:
        resp = requests.post(TYPESENSE_URL, json=payload, headers=headers, timeout=10)
        hits = resp.json()["results"][0].get("hits", [])
        return [formatta_prodotto(h["document"]) for h in hits]
    except:
        return []


def genera_keywords(domanda):
    """AI estrae le keyword di ricerca dalla domanda del cliente"""
    risposta = chiedi_ai([{
        "role": "user",
        "content": f"""Il cliente dice: "{domanda}"

Estrai le keyword di ricerca per trovare il prodotto su Tecnomat.
Genera 2-3 varianti di ricerca, SOLO il nome del prodotto senza aggettivi.

Esempio: "porta blindata più economica" → porta blindata, porta blindata classe 3
Esempio: "vite che buca il ferro" → vite autoperforante, vite autofilettante lamiera

Rispondi SOLO con le keyword, una per riga."""
    }], max_tokens=100)
    
    if not risposta:
        return [domanda]
    
    keywords = [k.strip() for k in risposta.split('\n') if k.strip() and len(k.strip()) > 2]
    print(f"🔑 Keywords: {keywords}")
    return keywords[:3] if keywords else [domanda]


async def invia_prodotto(update, p, testo_intro=""):
    testo = (
        f"*{p['nome']}*\n"
        f"🏷 {p['brand'] or 'N/D'}\n"
        f"🔢 `{p['sku']}`\n"
        f"💰 *{p['prezzo']}*\n"
        f"{'✅' if p['stock']=='disponibile' else '❌'} {p['stock'].capitalize()}\n"
    )
    if p['url']:
        testo += f"🔗 [Vedi su Tecnomat](https://www.tecnomat.it{p['url']})\n"

    if p['immagine'] and p['immagine'].startswith('http'):
        try:
            await update.message.reply_photo(
                photo=p['immagine'],
                caption=(testo_intro + "\n\n" + testo if testo_intro else testo),
                parse_mode='Markdown'
            )
            return
        except:
            pass
    
    msg = (testo_intro + "\n\n" + testo) if testo_intro else testo
    await update.message.reply_text(msg, parse_mode='Markdown')


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👷 *Ciao! Sono Marco, il tuo commesso virtuale Tecnomat!*\n\n"
        "Dimmi cosa ti serve, come faresti in negozio:\n\n"
        "• `porta blindata più economica`\n"
        "• `ho bisogno di una vite che buca il ferro`\n"
        "• `tubo flessibile per il gas della cucina`\n"
        "• `dammi una lista di valvole sfera da 3/4`\n"
        "• `1234567` ← codice prodotto\n\n"
        "Dimmi cosa cerchi! 💬",
        parse_mode='Markdown'
    )


async def cerca(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.message.text.strip()

    if len(query) < 2:
        await update.message.reply_text("Dimmi cosa cerchi!")
        return

    # Ricerca per SKU esatto
    if is_sku(query):
        msg = await update.message.reply_text(f"🔢 Cerco il codice *{query}*...", parse_mode='Markdown')
        loop = asyncio.get_event_loop()
        prodotti = await loop.run_in_executor(None, cerca_per_sku, query)
        await msg.delete()
        if not prodotti:
            await update.message.reply_text(f"❌ Nessun prodotto con codice `{query}`\nProva con un altro codice.", parse_mode='Markdown')
            return
        await invia_prodotto(update, prodotti[0], testo_intro=f"✅ Trovato il prodotto con codice {query}:")
        return

    # Ricerca conversazionale
    msg = await update.message.reply_text("🔍 Cerco nel catalogo...", parse_mode='Markdown')
    loop = asyncio.get_event_loop()

    # Step 1: Estrai keyword
    keywords = await loop.run_in_executor(None, genera_keywords, query)

    # Step 2: Cerca su Typesense
    prodotti = await loop.run_in_executor(None, cerca_typesense_multi, keywords, 20)

    if not prodotti:
        await msg.delete()
        await update.message.reply_text(
            "😕 Non ho trovato niente per questa ricerca.\nProva a descrivere diversamente il prodotto!",
            parse_mode='Markdown'
        )
        return

    # Step 3: Il commesso ragiona e risponde
    risposta_commesso = await loop.run_in_executor(None, commesso_risponde, query, prodotti)
    await msg.delete()

    if not risposta_commesso:
        await update.message.reply_text("❌ Errore nella risposta AI, riprova.")
        return

    print(f"🤖 Commesso risponde: {risposta_commesso}")

    # Estrai testo e numeri prodotti dalla risposta
    testo_commesso = ""
    numeri_prodotti = []

    for riga in risposta_commesso.split('\n'):
        if riga.startswith('PRODOTTI:'):
            codici = riga.replace('PRODOTTI:', '').strip()
            if 'NESSUNO' in codici.upper():
                await update.message.reply_text(
                    f"😕 {testo_commesso}\n\nNon ho trovato prodotti adatti. Prova a descrivere diversamente!"
                )
                return
            try:
                numeri_prodotti = [int(n.strip()) - 1 for n in codici.split(',') if n.strip().isdigit()]
            except:
                pass
        else:
            if riga.strip():
                testo_commesso += riga + "\n"

    if not numeri_prodotti:
        await update.message.reply_text(
            f"😕 {testo_commesso.strip()}\n\nNon ho trovato prodotti adatti!"
        )
        return

    # Invia risposta del commesso + prodotti
    prodotti_selezionati = [prodotti[n] for n in numeri_prodotti if 0 <= n < len(prodotti)]

    if len(prodotti_selezionati) == 1:
        await invia_prodotto(update, prodotti_selezionati[0], testo_intro=f"💬 {testo_commesso.strip()}")
    else:
        await update.message.reply_text(f"💬 {testo_commesso.strip()}", parse_mode='Markdown')
        for i, p in enumerate(prodotti_selezionati, 1):
            await invia_prodotto(update, p)
            await asyncio.sleep(0.3)


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📖 *Come parlare con Marco:*\n\n"
        "Parla naturalmente come in negozio:\n"
        "• `porta blindata più economica`\n"
        "• `ho bisogno di una vite che buca il ferro`\n"
        "• `lista rubinetti miscelatori`\n\n"
        "Codice prodotto diretto:\n`1234567`\n\n"
        "/start /help",
        parse_mode='Markdown'
    )


def main():
    print("🚀 Tecnomat Bot v7 — Il Commesso AI")
    print("👷 Marco è pronto ad assistere i clienti!")
    print("⏹  Ctrl+C per fermare\n")
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler('start', start))
    app.add_handler(CommandHandler('help', help_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, cerca))
    app.run_polling()


if __name__ == "__main__":
    main()

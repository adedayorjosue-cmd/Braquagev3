#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import random
import sqlite3
import logging
import asyncio
import traceback
from datetime import datetime, timedelta
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, JobQueue, filters

# Configuration du logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Initialisation de la base de données avec persistance
def init_db():
    try:
        conn = sqlite3.connect('braquage_game.db', check_same_thread=False)
        c = conn.cursor()
        
        # Table des joueurs
        c.execute('''CREATE TABLE IF NOT EXISTS players
                     (user_id INTEGER PRIMARY KEY,
                      username TEXT,
                      first_name TEXT,
                      balance REAL DEFAULT 500000,
                      bank_balance REAL DEFAULT 0,
                      total_earned REAL DEFAULT 0,
                      total_lost REAL DEFAULT 0,
                      successful_heists INTEGER DEFAULT 0,
                      failed_heists INTEGER DEFAULT 0,
                      successful_robs INTEGER DEFAULT 0,
                      failed_robs INTEGER DEFAULT 0,
                      casino_wins INTEGER DEFAULT 0,
                      casino_losses INTEGER DEFAULT 0,
                      horse_wins INTEGER DEFAULT 0,
                      horse_losses INTEGER DEFAULT 0,
                      last_rob TIMESTAMP,
                      last_heist TIMESTAMP)''')
        
        # Table des braquages actifs
        c.execute('''CREATE TABLE IF NOT EXISTS active_heists
                     (heist_id INTEGER PRIMARY KEY AUTOINCREMENT,
                      creator_id INTEGER,
                      bet_amount REAL,
                      chat_id INTEGER,
                      message_id INTEGER,
                      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                      status TEXT DEFAULT 'active',
                      expires_at TIMESTAMP)''')
        
        # Table des participants aux braquages
        # ✅ NOUVEAU CODE (CORRIGÉ)
        c.execute('''CREATE TABLE IF NOT EXISTS horse_bets
             (bet_id INTEGER PRIMARY KEY AUTOINCREMENT,
              race_id INTEGER,
              user_id INTEGER,
              horse_number INTEGER,
              bet_amount REAL)''')

# Ajouter un index unique pour éviter les doublons
        c.execute('''CREATE UNIQUE INDEX IF NOT EXISTS idx_horse_bets_unique 
             ON horse_bets(race_id, user_id)''')
        
        # Table des amendes
        c.execute('''CREATE TABLE IF NOT EXISTS fines
                     (fine_id INTEGER PRIMARY KEY AUTOINCREMENT,
                      user_id INTEGER,
                      amount REAL,
                      reason TEXT,
                      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                      paid BOOLEAN DEFAULT FALSE)''')
        
        # Table du casino
        c.execute('''CREATE TABLE IF NOT EXISTS casino_games
                     (game_id INTEGER PRIMARY KEY AUTOINCREMENT,
                      user_id INTEGER,
                      bet_amount REAL,
                      game_type TEXT,
                      result TEXT,
                      multiplier REAL,
                      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        
        # Table des courses de chevaux
        c.execute('''CREATE TABLE IF NOT EXISTS horse_races
                     (race_id INTEGER PRIMARY KEY AUTOINCREMENT,
                      creator_id INTEGER,
                      chat_id INTEGER,
                      message_id INTEGER,
                      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                      status TEXT DEFAULT 'active',
                      expires_at TIMESTAMP,
                      winning_horse INTEGER)''')
        
        # Table des paris sur les chevaux
        c.execute('''CREATE TABLE IF NOT EXISTS horse_bets
                     (bet_id INTEGER PRIMARY KEY AUTOINCREMENT,
                      race_id INTEGER,
                      user_id INTEGER,
                      horse_number INTEGER,
                      bet_amount REAL,
                      placed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                      PRIMARY KEY (race_id, user_id))''')
        
        conn.commit()
        return conn
    except Exception as e:
        logger.error(f"Erreur init_db: {e}")
        return None

# Connexion globale à la base de données
db_conn = None

def get_db():
    global db_conn
    try:
        if db_conn is None:
            db_conn = init_db()
        return db_conn
    except Exception as e:
        logger.error(f"Erreur get_db: {e}")
        return None

# Fonction pour auto-enregistrer les utilisateurs
def auto_register_user(user_id, username, first_name):
    try:
        conn = get_db()
        if not conn:
            return False
        c = conn.cursor()
        
        c.execute("SELECT user_id FROM players WHERE user_id = ?", (user_id,))
        if c.fetchone():
            return True
        
        c.execute("INSERT INTO players (user_id, username, first_name) VALUES (?, ?, ?)",
                 (user_id, username or "Unknown", first_name or "Unknown"))
        conn.commit()
        logger.info(f"Nouvel utilisateur enregistré: {first_name} (ID: {user_id})")
        return True
    except Exception as e:
        logger.error(f"Erreur auto_register_user: {e}")
        return False

# Fonctions de gestion de la base de données
def get_player(user_id):
    try:
        conn = get_db()
        if not conn:
            return None
        c = conn.cursor()
        c.execute("SELECT * FROM players WHERE user_id = ?", (user_id,))
        player = c.fetchone()
        return player
    except Exception as e:
        logger.error(f"Erreur get_player: {e}")
        return None

def update_balance(user_id, amount, bank=False):
    try:
        conn = get_db()
        if not conn:
            return False
        c = conn.cursor()
        if bank:
            c.execute("UPDATE players SET bank_balance = bank_balance + ? WHERE user_id = ?",
                     (amount, user_id))
        else:
            c.execute("UPDATE players SET balance = balance + ? WHERE user_id = ?",
                     (amount, user_id))
        conn.commit()
        return True
    except Exception as e:
        logger.error(f"Erreur update_balance: {e}")
        return False

def get_leaderboard(limit=10):
    try:
        conn = get_db()
        if not conn:
            return []
        c = conn.cursor()
        c.execute("""SELECT user_id, username, first_name, balance, bank_balance,
                     (balance + bank_balance) as total 
                     FROM players ORDER BY total DESC LIMIT ?""", (limit,))
        leaders = c.fetchall()
        return leaders
    except Exception as e:
        logger.error(f"Erreur get_leaderboard: {e}")
        return []

def format_money(amount):
    try:
        return f"{int(amount):,}".replace(",", " ")
    except:
        return "0"

def escape_md(text):
    if not text:
        return ""
    chars = ['_', '*', '[', ']', '(', ')', '~', '`', '>', '#', '+', '-', '=', '|', '{', '}', '.', '!']
    for char in chars:
        text = str(text).replace(char, f'\\{char}')
    return text

# ==================== COMMANDES DU BOT ====================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        user_id = update.effective_user.id
        username = update.effective_user.username
        first_name = update.effective_user.first_name
        
        auto_register_user(user_id, username, first_name)
        
        welcome_text = f"""
🎮 *BIENVENUE DANS LE JEU DE BRAQUAGE*

💰 Capital de départ: *500 000 $*

📋 *COMMANDES DISPONIBLES:*

💳 */acc* - Voir votre compte
🏆 */classement* - Top 10 des plus riches

🔫 */braquage <montant>* - Lancer/rejoindre un braquage
❌ */cancelbraquage* - Annuler votre braquage

🎯 */rob* - Voler un joueur
💸 */pay <montant>* - Donner de l'argent

🎰 */casino <montant>* - Machine à sous
🎡 */roulette <montant> <couleur>* - Roulette

🐴 */coursedechevaux* - Lancer une course
🏇 */cheval <numéro> <montant>* - Parier sur un cheval
❌ */cancelcourse* - Annuler la course

🏦 */bank <montant>* - Déposer en banque
💰 */withdraw <montant>* - Retirer de la banque

⚖️ */payfine <ID>* - Payer une amende
📖 */help* - Aide détaillée
        """
        await update.message.reply_text(welcome_text, parse_mode='Markdown')
    except Exception as e:
        logger.error(f"Erreur start: {traceback.format_exc()}")
        await update.message.reply_text("❌ Une erreur est survenue.")

async def account(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        user_id = update.effective_user.id
        auto_register_user(user_id, update.effective_user.username, update.effective_user.first_name)
        
        if update.message.reply_to_message:
            target_user = update.message.reply_to_message.from_user
            auto_register_user(target_user.id, target_user.username, target_user.first_name)
            
            player = get_player(target_user.id)
            if player:
                total = player[3] + player[4]
                name = target_user.first_name or target_user.username or str(target_user.id)
                
                account_text = f"""
💳 *Compte de {escape_md(name)}*
━━━━━━━━━━━━━━━━━
💰 *Solde : {format_money(total)} $*
━━━━━━━━━━━━━━━━━
💵 Liquide : {format_money(player[3])} $
🏦 Banque : {format_money(player[4])} $
━━━━━━━━━━━━━━━━━
✅ Braquages : {player[5]} | ❌ {player[6]}
🎯 Vols : {player[7]} | 💨 {player[8]}
🎰 Casino : {player[9]} | 💔 {player[10]}
🐴 Courses : {player[11] if len(player) > 11 else 0} | 🏇 {player[12] if len(player) > 12 else 0}
                """
                await update.message.reply_text(account_text, parse_mode='Markdown')
        else:
            player = get_player(user_id)
            if player:
                total = player[3] + player[4]
                name = update.effective_user.first_name or update.effective_user.username or str(user_id)
                
                account_text = f"""
💳 *Compte de {escape_md(name)}*
━━━━━━━━━━━━━━━━━
💰 *Solde : {format_money(total)} $*
━━━━━━━━━━━━━━━━━
💵 Liquide : {format_money(player[3])} $
🏦 Banque : {format_money(player[4])} $
━━━━━━━━━━━━━━━━━
✅ Braquages : {player[5]} | ❌ {player[6]}
🎯 Vols : {player[7]} | 💨 {player[8]}
🎰 Casino : {player[9]} | 💔 {player[10]}
🐴 Courses : {player[11] if len(player) > 11 else 0} | 🏇 {player[12] if len(player) > 12 else 0}
                """
                await update.message.reply_text(account_text, parse_mode='Markdown')
    except Exception as e:
        logger.error(f"Erreur account: {traceback.format_exc()}")
        await update.message.reply_text("❌ Une erreur est survenue.")

async def braquage(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        user_id = update.effective_user.id
        username = update.effective_user.username
        first_name = update.effective_user.first_name
        
        auto_register_user(user_id, username, first_name)
        
        player = get_player(user_id)
        if not player:
            await update.message.reply_text("❌ Erreur lors de la récupération de votre compte")
            return
        
        if not context.args:
            await update.message.reply_text(
                "❌ Format: `/braquage <montant>`\n"
                "Exemple: `/braquage 1000000`\n\n"
                "💰 Pour lancer un nouveau braquage\n"
                "👥 Pour rejoindre un braquage existant",
                parse_mode='Markdown'
            )
            return
        
        try:
            amount = float(context.args[0])
            if amount <= 0:
                await update.message.reply_text("❌ Le montant doit être positif")
                return
            if amount < 10000:
                await update.message.reply_text("❌ Le montant minimum est de 10 000 $")
                return
        except ValueError:
            await update.message.reply_text("❌ Montant invalide")
            return
        
        if player[3] < amount:
            await update.message.reply_text(f"❌ Solde insuffisant. Vous avez {format_money(player[3])} $")
            return
        
        conn = get_db()
        if not conn:
            await update.message.reply_text("❌ Erreur de base de données")
            return
            
        c = conn.cursor()
        
        c.execute("SELECT * FROM active_heists WHERE chat_id = ? AND status = 'active'", 
                 (update.effective_chat.id,))
        existing_heist = c.fetchone()
        
        if existing_heist:
            heist_id = existing_heist[0]
            creator_id = existing_heist[1]
            bet_amount = existing_heist[2]
            
            if datetime.now() > datetime.fromisoformat(existing_heist[6]):
                c.execute("UPDATE active_heists SET status = 'expired' WHERE heist_id = ?", (heist_id,))
                conn.commit()
                await update.message.reply_text("❌ Ce braquage est terminé")
                return
            
            if user_id == creator_id:
                await update.message.reply_text("❌ Vous êtes déjà le créateur de ce braquage!")
                return
            
            c.execute("SELECT COUNT(*) FROM heist_participants WHERE heist_id = ?", (heist_id,))
            count = c.fetchone()[0]
            
            if count >= 6:
                await update.message.reply_text("❌ Le braquage est complet (6 joueurs maximum)")
                return
            
            c.execute("SELECT * FROM heist_participants WHERE heist_id = ? AND user_id = ?", 
                     (heist_id, user_id))
            if c.fetchone():
                await update.message.reply_text("❌ Vous participez déjà à ce braquage")
                return
            
            if amount != bet_amount:
                await update.message.reply_text(
                    f"❌ La mise doit être de *{format_money(bet_amount)} $* comme le créateur",
                    parse_mode='Markdown'
                )
                return
            
            c.execute("INSERT INTO heist_participants (heist_id, user_id, bet_amount) VALUES (?, ?, ?)",
                     (heist_id, user_id, amount))
            c.execute("UPDATE players SET balance = balance - ? WHERE user_id = ?", (amount, user_id))
            conn.commit()
            
            c.execute("SELECT COUNT(*) FROM heist_participants WHERE heist_id = ?", (heist_id,))
            new_count = c.fetchone()[0]
            
            await update.message.reply_text(
                f"✅ *Vous avez rejoint le braquage!*\n\n"
                f"👥 Participants: *{new_count}/6*\n"
                f"💰 Votre mise: *{format_money(amount)} $*",
                parse_mode='Markdown'
            )
            
            try:
                time_left = datetime.fromisoformat(existing_heist[6]) - datetime.now()
                minutes_left = int(time_left.total_seconds() / 60)
                seconds_left = int(time_left.total_seconds() % 60)
                
                await context.bot.edit_message_text(
                    chat_id=update.effective_chat.id,
                    message_id=existing_heist[4],
                    text=f"🔫 *BRAQUAGE EN COURS!* 🔫\n\n"
                         f"💰 Mise: *{format_money(bet_amount)} $*\n"
                         f"👥 Participants: *{new_count}/6*\n"
                         f"⏰ Temps restant: *{minutes_left}m {seconds_left}s*\n\n"
                         f"Pour rejoindre: `/braquage {format_money(bet_amount)}`\n"
                         f"Pour annuler: `/cancelbraquage` (créateur)",
                    parse_mode='Markdown'
                )
            except:
                pass
            
            return
        
        expires_at = datetime.now() + timedelta(minutes=5)
        c.execute("""INSERT INTO active_heists (creator_id, bet_amount, chat_id, expires_at) 
                     VALUES (?, ?, ?, ?)""", 
                 (user_id, amount, update.effective_chat.id, expires_at))
        heist_id = c.lastrowid
        
        c.execute("INSERT INTO heist_participants (heist_id, user_id, bet_amount) VALUES (?, ?, ?)",
                 (heist_id, user_id, amount))
        
        c.execute("UPDATE players SET balance = balance - ? WHERE user_id = ?", (amount, user_id))
        conn.commit()
        
        braquage_text = f"""🔫 *BRAQUAGE LANCÉ!* 🔫

👤 Créateur: {escape_md(first_name)}
💰 Mise: *{format_money(amount)} $*
👥 Participants: *1/6*
⏰ Temps: *5 minutes*

Pour rejoindre: `/braquage {format_money(amount)}`
Pour annuler: `/cancelbraquage` (créateur uniquement)"""
        
        message = await update.message.reply_text(braquage_text, parse_mode='Markdown')
        
        c.execute("UPDATE active_heists SET message_id = ? WHERE heist_id = ?", 
                 (message.message_id, heist_id))
        conn.commit()
        
        context.job_queue.run_once(
            finish_heist,
            300,
            data={'heist_id': heist_id, 'chat_id': update.effective_chat.id},
            name=f"heist_{heist_id}"
        )
        
    except Exception as e:
        logger.error(f"Erreur braquage: {traceback.format_exc()}")
        await update.message.reply_text("❌ Une erreur est survenue.")

async def cancel_braquage_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        user_id = update.effective_user.id
        auto_register_user(user_id, update.effective_user.username, update.effective_user.first_name)
        
        conn = get_db()
        if not conn:
            await update.message.reply_text("❌ Erreur de base de données")
            return
            
        c = conn.cursor()
        
        c.execute("""SELECT * FROM active_heists 
                     WHERE creator_id = ? AND status = 'active'""", (user_id,))
        heist = c.fetchone()
        
        if not heist:
            await update.message.reply_text("❌ Vous n'avez pas de braquage en cours.")
            return
        
        await cancel_heist_process(heist, context)
        
        await update.message.reply_text("✅ Votre braquage a été annulé avec succès!")
        
    except Exception as e:
        logger.error(f"Erreur cancel_braquage: {traceback.format_exc()}")
        await update.message.reply_text("❌ Une erreur est survenue.")

async def cancel_heist_process(heist, context):
    try:
        heist_id = heist[0]
        chat_id = heist[3]
        
        conn = get_db()
        if not conn:
            return
            
        c = conn.cursor()
        
        c.execute("SELECT user_id, bet_amount FROM heist_participants WHERE heist_id = ?", (heist_id,))
        participants = c.fetchall()
        
        for participant_id, bet_amount in participants:
            c.execute("UPDATE players SET balance = balance + ? WHERE user_id = ?", 
                     (bet_amount, participant_id))
        
        c.execute("UPDATE active_heists SET status = 'cancelled' WHERE heist_id = ?", (heist_id,))
        conn.commit()
        
        current_jobs = context.job_queue.get_jobs_by_name(f"heist_{heist_id}")
        for job in current_jobs:
            job.schedule_removal()
        
        total_rembourse = sum(p[1] for p in participants)
        
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"❌ *BRAQUAGE ANNULÉ*\n\n"
                 f"Tous les participants ont été remboursés.\n"
                 f"💰 Total remboursé: *{format_money(total_rembourse)} $*",
            parse_mode='Markdown'
        )
        
    except Exception as e:
        logger.error(f"Erreur cancel_heist_process: {traceback.format_exc()}")

async def finish_heist(context: ContextTypes.DEFAULT_TYPE):
    try:
        job_data = context.job.data
        heist_id = job_data['heist_id']
        chat_id = job_data['chat_id']
        
        conn = get_db()
        if not conn:
            return
            
        c = conn.cursor()
        
        c.execute("SELECT * FROM active_heists WHERE heist_id = ? AND status = 'active'", (heist_id,))
        heist = c.fetchone()
        if not heist:
            return
        
        c.execute("SELECT user_id, bet_amount FROM heist_participants WHERE heist_id = ?", (heist_id,))
        participants = c.fetchall()
        
        if not participants:
            return
        
        success = random.random() < 0.7
        
        result_message = ""
        
        if success:
            result_message = f"✅ *BRAQUAGE RÉUSSI!*\n\n"
            result_message += f"👥 Participants: *{len(participants)}*\n\n"
            result_message += "*Gains:*\n"
            
            for user_id, bet_amount in participants:
                gain = bet_amount * 2
                c.execute("""UPDATE players 
                            SET balance = balance + ?, 
                                successful_heists = successful_heists + 1, 
                                total_earned = total_earned + ? 
                            WHERE user_id = ?""",
                         (gain, gain, user_id))
                
                c.execute("SELECT first_name FROM players WHERE user_id = ?", (user_id,))
                player_name = c.fetchone()
                name = player_name[0] if player_name else f"Joueur {user_id}"
                
                result_message += f"👤 {escape_md(name)}: +{format_money(gain)} $\n"
        else:
            result_message = f"❌ *BRAQUAGE ÉCHOUÉ!*\n\n"
            result_message += f"👥 Participants: *{len(participants)}*\n\n"
            result_message += "*Pertes:*\n"
            
            for user_id, bet_amount in participants:
                loss = bet_amount
                c.execute("""UPDATE players 
                            SET balance = balance - ?, 
                                failed_heists = failed_heists + 1, 
                                total_lost = total_lost + ? 
                            WHERE user_id = ?""",
                         (loss, bet_amount, user_id))
                
                c.execute("SELECT first_name FROM players WHERE user_id = ?", (user_id,))
                player_name = c.fetchone()
                name = player_name[0] if player_name else f"Joueur {user_id}"
                
                result_message += f"👤 {escape_md(name)}: -{format_money(bet_amount * 2)} $\n"
        
        c.execute("UPDATE active_heists SET status = 'completed' WHERE heist_id = ?", (heist_id,))
        conn.commit()
        
        await context.bot.send_message(
            chat_id=chat_id,
            text=result_message,
            parse_mode='Markdown'
        )
        
    except Exception as e:
        logger.error(f"Erreur finish_heist: {traceback.format_exc()}")

async def rob(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        user_id = update.effective_user.id
        auto_register_user(user_id, update.effective_user.username, update.effective_user.first_name)
        
        player = get_player(user_id)
        if not player:
            await update.message.reply_text("❌ Erreur lors de la récupération de votre compte")
            return
        
        if not update.message.reply_to_message:
            await update.message.reply_text("❌ Répondez au message du joueur à voler")
            return
        
        target_user = update.message.reply_to_message.from_user
        auto_register_user(target_user.id, target_user.username, target_user.first_name)
        
        if target_user.id == user_id:
            await update.message.reply_text("❌ Vous ne pouvez pas vous voler vous-même!")
            return
        
        target = get_player(target_user.id)
        if not target:
            await update.message.reply_text("❌ Ce joueur n'a pas de compte")
            return
        
        if target[3] <= 0:
            await update.message.reply_text("❌ Ce joueur n'a pas d'argent liquide")
            return
        
        steal_percentage = random.uniform(0.05, 0.20)
        steal_amount = target[3] * steal_percentage
        
        success = random.random() < 0.15
        
        conn = get_db()
        if not conn:
            await update.message.reply_text("❌ Erreur de base de données")
            return
            
        c = conn.cursor()
        
        if success:
            c.execute("UPDATE players SET balance = balance - ? WHERE user_id = ?", 
                     (steal_amount, target_user.id))
            c.execute("""UPDATE players 
                        SET balance = balance + ?, 
                            successful_robs = successful_robs + 1, 
                            total_earned = total_earned + ? 
                        WHERE user_id = ?""",
                     (steal_amount, steal_amount, user_id))
            conn.commit()
            
            await update.message.reply_text(
                f"🎯 *VOL RÉUSSI!*\n\n"
                f"Vous avez volé *{format_money(steal_amount)} $* à {escape_md(target_user.first_name)}!",
                parse_mode='Markdown'
            )
        else:
            fine_amount = 1000000
            
            c.execute("INSERT INTO fines (user_id, amount, reason) VALUES (?, ?, ?)",
                     (user_id, fine_amount, f"Vol raté contre {target_user.first_name}"))
            c.execute("UPDATE players SET failed_robs = failed_robs + 1 WHERE user_id = ?", (user_id,))
            conn.commit()
            
            await update.message.reply_text(
                f"💨 *VOL ÉCHOUÉ!*\n\n"
                f"Amende: *{format_money(fine_amount)} $*\n"
                f"Utilisez `/payfine {user_id}` pour payer l'amende",
                parse_mode='Markdown'
            )
            
    except Exception as e:
        logger.error(f"Erreur rob: {traceback.format_exc()}")
        await update.message.reply_text("❌ Une erreur est survenue.")

async def pay(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        user_id = update.effective_user.id
        auto_register_user(user_id, update.effective_user.username, update.effective_user.first_name)
        
        player = get_player(user_id)
        if not player:
            await update.message.reply_text("❌ Erreur lors de la récupération de votre compte")
            return
        
        if not update.message.reply_to_message:
            await update.message.reply_text("❌ Répondez au message du joueur à qui donner de l'argent")
            return
        
        if not context.args:
            await update.message.reply_text("❌ Format: /pay [montant]")
            return
        
        try:
            amount = float(context.args[0])
            if amount <= 0:
                await update.message.reply_text("❌ Le montant doit être positif")
                return
        except ValueError:
            await update.message.reply_text("❌ Montant invalide")
            return
        
        if player[3] < amount:
            await update.message.reply_text(f"❌ Solde insuffisant. Vous avez {format_money(player[3])} $")
            return
        
        target_user = update.message.reply_to_message.from_user
        auto_register_user(target_user.id, target_user.username, target_user.first_name)
        
        if target_user.id == user_id:
            await update.message.reply_text("❌ Vous ne pouvez pas vous donner de l'argent à vous-même!")
            return
        
        conn = get_db()
        if not conn:
            await update.message.reply_text("❌ Erreur de base de données")
            return
            
        c = conn.cursor()
        c.execute("UPDATE players SET balance = balance - ? WHERE user_id = ?", (amount, user_id))
        c.execute("UPDATE players SET balance = balance + ? WHERE user_id = ?", (amount, target_user.id))
        conn.commit()
        
        await update.message.reply_text(
            f"💸 *TRANSFERT RÉUSSI!*\n\n"
            f"Vous avez envoyé *{format_money(amount)} $* à {escape_md(target_user.first_name)}",
            parse_mode='Markdown'
        )
        
    except Exception as e:
        logger.error(f"Erreur pay: {traceback.format_exc()}")
        await update.message.reply_text("❌ Une erreur est survenue.")

# ==================== COURSE DE CHEVAUX ====================

async def course_de_chevaux(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Lance une nouvelle course de chevaux"""
    try:
        user_id = update.effective_user.id
        auto_register_user(user_id, update.effective_user.username, update.effective_user.first_name)
        
        conn = get_db()
        if not conn:
            await update.message.reply_text("❌ Erreur de base de données")
            return
            
        c = conn.cursor()
        
        # Vérifier si une course est déjà en cours
        c.execute("SELECT * FROM horse_races WHERE chat_id = ? AND status = 'active'", 
                 (update.effective_chat.id,))
        existing_race = c.fetchone()
        
        if existing_race:
            await update.message.reply_text("❌ Une course est déjà en cours dans ce groupe!")
            return
        
        # Créer la course
        expires_at = datetime.now() + timedelta(minutes=3)
        c.execute("""INSERT INTO horse_races (creator_id, chat_id, expires_at) 
                     VALUES (?, ?, ?)""", 
                 (user_id, update.effective_chat.id, expires_at))
        race_id = c.lastrowid
        conn.commit()
        
        # Créer la liste des chevaux avec des noms et émojis
        horses = [
            ("🐎", "Éclair Noir", "noir"),
            ("🏇", "Tempête Blanche", "blanc"),
            ("🐴", "Foudre Rouge", "rouge"),
            ("🦄", "Mystique Bleu", "bleu"),
            ("🐎", "Tornade Grise", "gris"),
            ("🏇", "Diamant d'Or", "doré"),
            ("🐴", "Phénix de Feu", "orange"),
            ("🦄", "Lune Argentée", "argent"),
            ("🐎", "Orage Céleste", "violet"),
            ("🏇", "Espoir du Désert", "marron")
        ]
        
        race_text = f"""🐴 *COURSE DE CHEVAUX!* 🐴

🏁 *Départ dans 3 minutes!*

*Chevaux disponibles:*
"""
        for i, (emoji, name, color) in enumerate(horses, 1):
            race_text += f"{emoji} *N°{i}* - {name} ({color})\n"
        
        race_text += f"""
💰 *Pour parier:* `/cheval <numéro> <montant>`
Exemple: `/cheval 3 50000`

👥 Maximum 10 joueurs
⏰ La course démarre automatiquement dans 3 minutes!
❌ `/cancelcourse` pour annuler (créateur uniquement)
"""
        
        message = await update.message.reply_text(race_text, parse_mode='Markdown')
        
        c.execute("UPDATE horse_races SET message_id = ? WHERE race_id = ?", 
                 (message.message_id, race_id))
        conn.commit()
        
        # Programmer la fin de la course
        context.job_queue.run_once(
            finish_horse_race,
            180,  # 3 minutes
            data={'race_id': race_id, 'chat_id': update.effective_chat.id, 'horses': horses},
            name=f"race_{race_id}"
        )
        
    except Exception as e:
        logger.error(f"Erreur course_de_chevaux: {traceback.format_exc()}")
        await update.message.reply_text("❌ Une erreur est survenue.")

async def cheval(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Parier sur un cheval"""
    try:
        user_id = update.effective_user.id
        auto_register_user(user_id, update.effective_user.username, update.effective_user.first_name)
        
        player = get_player(user_id)
        if not player:
            await update.message.reply_text("❌ Erreur lors de la récupération de votre compte")
            return
        
        if len(context.args) < 2:
            await update.message.reply_text(
                "❌ Format: `/cheval <numéro> <montant>`\n"
                "Exemple: `/cheval 3 50000`",
                parse_mode='Markdown'
            )
            return
        
        try:
            horse_number = int(context.args[0])
            amount = float(context.args[1])
            
            if horse_number < 1 or horse_number > 10:
                await update.message.reply_text("❌ Numéro de cheval invalide (1-10)")
                return
            
            if amount <= 0 or amount < 1000:
                await update.message.reply_text("❌ Montant minimum: 1 000 $")
                return
        except ValueError:
            await update.message.reply_text("❌ Format invalide. Utilisez: /cheval <numéro> <montant>")
            return
        
        if player[3] < amount:
            await update.message.reply_text(f"❌ Solde insuffisant. Vous avez {format_money(player[3])} $")
            return
        
        conn = get_db()
        if not conn:
            await update.message.reply_text("❌ Erreur de base de données")
            return
            
        c = conn.cursor()
        
        # Vérifier si une course est active
        c.execute("SELECT * FROM horse_races WHERE chat_id = ? AND status = 'active'", 
                 (update.effective_chat.id,))
        race = c.fetchone()
        
        if not race:
            await update.message.reply_text("❌ Aucune course en cours. Lancez-en une avec /coursedechevaux")
            return
        
        race_id = race[0]
        
        # Vérifier le nombre de joueurs
        c.execute("SELECT COUNT(DISTINCT user_id) FROM horse_bets WHERE race_id = ?", (race_id,))
        player_count = c.fetchone()[0]
        
        if player_count >= 10:
            await update.message.reply_text("❌ La course est complète (10 joueurs maximum)")
            return
        
        # Vérifier si l'utilisateur a déjà parié
        c.execute("SELECT * FROM horse_bets WHERE race_id = ? AND user_id = ?", (race_id, user_id))
        if c.fetchone():
            await update.message.reply_text("❌ Vous avez déjà parié sur cette course!")
            return
        
        # Enregistrer le pari
        c.execute("INSERT INTO horse_bets (race_id, user_id, horse_number, bet_amount) VALUES (?, ?, ?, ?)",
                 (race_id, user_id, horse_number, amount))
        c.execute("UPDATE players SET balance = balance - ? WHERE user_id = ?", (amount, user_id))
        conn.commit()
        
        # Récupérer les noms des chevaux
        horses = [
            "Éclair Noir", "Tempête Blanche", "Foudre Rouge", "Mystique Bleu", "Tornade Grise",
            "Diamant d'Or", "Phénix de Feu", "Lune Argentée", "Orage Céleste", "Espoir du Désert"
        ]
        
        await update.message.reply_text(
            f"🏇 *PARI PLACÉ!*\n\n"
            f"Cheval N°{horse_number}: *{horses[horse_number-1]}*\n"
            f"💰 Mise: *{format_money(amount)} $*\n\n"
            f"⏰ La course démarre bientôt!",
            parse_mode='Markdown'
        )
        
        # Mettre à jour le message de la course
        c.execute("SELECT user_id, horse_number, bet_amount FROM horse_bets WHERE race_id = ?", (race_id,))
        bets = c.fetchall()
        
        time_left = datetime.fromisoformat(race[6]) - datetime.now()
        minutes_left = int(time_left.total_seconds() / 60)
        seconds_left = int(time_left.total_seconds() % 60)
        
        race_update = f"""🐴 *COURSE DE CHEVAUX!* 🐴

🏁 *Départ dans {minutes_left}m {seconds_left}s*

*Parieurs ({len(bets)}/10):*
"""
        for bet_user_id, bet_horse, bet_amount in bets:
            c.execute("SELECT first_name FROM players WHERE user_id = ?", (bet_user_id,))
            player_name = c.fetchone()
            name = player_name[0] if player_name else f"Joueur {bet_user_id}"
            race_update += f"👤 {escape_md(name)} - Cheval N°{bet_horse} ({format_money(bet_amount)} $)\n"
        
        race_update += f"\n💰 */cheval <numéro> <montant>* pour parier!"
        
        try:
            await context.bot.edit_message_text(
                chat_id=update.effective_chat.id,
                message_id=race[3],
                text=race_update,
                parse_mode='Markdown'
            )
        except:
            pass
        
    except Exception as e:
        logger.error(f"Erreur cheval: {traceback.format_exc()}")
        await update.message.reply_text("❌ Une erreur est survenue.")

async def cancel_course_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Annuler une course de chevaux"""
    try:
        user_id = update.effective_user.id
        auto_register_user(user_id, update.effective_user.username, update.effective_user.first_name)
        
        conn = get_db()
        if not conn:
            await update.message.reply_text("❌ Erreur de base de données")
            return
            
        c = conn.cursor()
        
        c.execute("""SELECT * FROM horse_races 
                     WHERE creator_id = ? AND status = 'active'""", (user_id,))
        race = c.fetchone()
        
        if not race:
            await update.message.reply_text("❌ Vous n'avez pas de course en cours.")
            return
        
        race_id = race[0]
        chat_id = race[2]
        
        # Rembourser tous les parieurs
        c.execute("SELECT user_id, bet_amount FROM horse_bets WHERE race_id = ?", (race_id,))
        bets = c.fetchall()
        
        for bet_user_id, bet_amount in bets:
            c.execute("UPDATE players SET balance = balance + ? WHERE user_id = ?", 
                     (bet_amount, bet_user_id))
        
        c.execute("UPDATE horse_races SET status = 'cancelled' WHERE race_id = ?", (race_id,))
        conn.commit()
        
        # Annuler le job
        current_jobs = context.job_queue.get_jobs_by_name(f"race_{race_id}")
        for job in current_jobs:
            job.schedule_removal()
        
        total_rembourse = sum(b[1] for b in bets)
        
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"❌ *COURSE ANNULÉE*\n\n"
                 f"Tous les parieurs ont été remboursés.\n"
                 f"👥 Parieurs remboursés: {len(bets)}\n"
                 f"💰 Total remboursé: *{format_money(total_rembourse)} $*",
            parse_mode='Markdown'
        )
        
        await update.message.reply_text("✅ Course annulée avec succès!")
        
    except Exception as e:
        logger.error(f"Erreur cancel_course: {traceback.format_exc()}")
        await update.message.reply_text("❌ Une erreur est survenue.")

async def finish_horse_race(context: ContextTypes.DEFAULT_TYPE):
    """Terminer la course de chevaux"""
    try:
        job_data = context.job.data
        race_id = job_data['race_id']
        chat_id = job_data['chat_id']
        horses = job_data['horses']
        
        conn = get_db()
        if not conn:
            return
            
        c = conn.cursor()
        
        c.execute("SELECT * FROM horse_races WHERE race_id = ? AND status = 'active'", (race_id,))
        race = c.fetchone()
        if not race:
            return
        
        c.execute("SELECT user_id, horse_number, bet_amount FROM horse_bets WHERE race_id = ?", (race_id,))
        bets = c.fetchall()
        
        if not bets:
            c.execute("UPDATE horse_races SET status = 'completed' WHERE race_id = ?", (race_id,))
            conn.commit()
            
            await context.bot.send_message(
                chat_id=chat_id,
                text="🐴 *COURSE ANNULÉE*\n\nAucun parieur n'a participé à la course.",
                parse_mode='Markdown'
            )
            return
        
        # Déterminer le cheval gagnant (aléatoire)
        winning_horse = random.randint(1, 10)
        
        # Calculer le total des mises
        total_bets = sum(b[2] for b in bets)
        
        # Trouver les gagnants
        winners = [(user_id, bet_amount) for user_id, horse_num, bet_amount in bets if horse_num == winning_horse]
        
        result_text = f"""🐴 *ARRIVÉE DE LA COURSE!* 🐴

🏆 *Cheval gagnant: N°{winning_horse} - {horses[winning_horse-1][0]} {horses[winning_horse-1][1]}*

"""
        
        if winners:
            # Les gagnants se partagent le pot total
            prize_per_winner = total_bets / len(winners)
            
            result_text += f"🎉 *FÉLICITATIONS AUX GAGNANTS!*\n\n"
            result_text += f"💰 Pot total: *{format_money(total_bets)} $*\n"
            result_text += f"💵 Gain par gagnant: *{format_money(prize_per_winner)} $*\n\n"
            
            for user_id, bet_amount in winners:
                c.execute("""UPDATE players 
                            SET balance = balance + ?, 
                                horse_wins = horse_wins + 1, 
                                total_earned = total_earned + ? 
                            WHERE user_id = ?""",
                         (prize_per_winner, prize_per_winner, user_id))
                
                c.execute("SELECT first_name FROM players WHERE user_id = ?", (user_id,))
                player_name = c.fetchone()
                name = player_name[0] if player_name else f"Joueur {user_id}"
                
                result_text += f"👤 {escape_md(name)}: +{format_money(prize_per_winner)} $\n"
                        
            # Mettre à jour les perdants
            losers = [(user_id, bet_amount) for user_id, horse_num, bet_amount in bets if horse_num != winning_horse]
            for user_id, bet_amount in losers:
                c.execute("""UPDATE players 
                            SET horse_losses = horse_losses + 1,
                                total_lost = total_lost + ?
                            WHERE user_id = ?""",
                         (bet_amount, user_id))
        else:
            result_text += "Aucun gagnant!\n"
        
        # Afficher tous les parieurs
        result_text += f"\n📊 *Parieurs:*\n"
        for user_id, horse_num, bet_amount in bets:
            c.execute("SELECT first_name FROM players WHERE user_id = ?", (user_id,))
            player_name = c.fetchone()
            name = player_name[0] if player_name else f"Joueur {user_id}"
            
            emoji = horses[horse_num-1][0]
            horse_name = horses[horse_num-1][1]
            status = "✅" if horse_num == winning_horse else "❌"
            
            result_text += f"{status} {emoji} {escape_md(name)} - N°{horse_num} ({format_money(bet_amount)} $)\n"
        
        c.execute("UPDATE horse_races SET status = 'completed', winning_horse = ? WHERE race_id = ?", 
                 (winning_horse, race_id))
        conn.commit()
        
        await context.bot.send_message(
            chat_id=chat_id,
            text=result_text,
            parse_mode='Markdown'
        )
        
    except Exception as e:
        logger.error(f"Erreur finish_horse_race: {traceback.format_exc()}")

# ==================== CASINO ====================

async def casino(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        user_id = update.effective_user.id
        auto_register_user(user_id, update.effective_user.username, update.effective_user.first_name)
        
        player = get_player(user_id)
        if not player:
            await update.message.reply_text("❌ Erreur lors de la récupération de votre compte")
            return
        
        if not context.args:
            await update.message.reply_text(
                "🎰 *CASINO*\n\n"
                "`/casino [montant]` - Machine à sous\n"
                "`/roulette [montant] [rouge/noir/vert]` - Roulette",
                parse_mode='Markdown'
            )
            return
        
        try:
            amount = float(context.args[0])
            if amount <= 0 or amount < 1000:
                await update.message.reply_text("❌ Montant minimum: 1 000 $")
                return
        except ValueError:
            await update.message.reply_text("❌ Montant invalide")
            return
        
        if player[3] < amount:
            await update.message.reply_text(f"❌ Solde insuffisant. Vous avez {format_money(player[3])} $")
            return
        
        symbols = ["🍒", "🍋", "🍊", "7️⃣", "💎", "🌟"]
        result = [random.choice(symbols) for _ in range(3)]
        
        if result[0] == result[1] == result[2]:
            if result[0] == "💎":
                multiplier = 10
            elif result[0] == "7️⃣":
                multiplier = 5
            elif result[0] == "🌟":
                multiplier = 3
            else:
                multiplier = 2
        elif result[0] == result[1] or result[1] == result[2]:
            multiplier = 1
        else:
            multiplier = 0
        
        conn = get_db()
        if not conn:
            await update.message.reply_text("❌ Erreur de base de données")
            return
            
        c = conn.cursor()
        
        gain = amount * multiplier
        if multiplier > 0:
            c.execute("""UPDATE players 
                        SET balance = balance + ?, 
                            casino_wins = casino_wins + 1, 
                            total_earned = total_earned + ? 
                        WHERE user_id = ?""",
                     (gain, gain, user_id))
        else:
            c.execute("""UPDATE players 
                        SET balance = balance - ?, 
                            casino_losses = casino_losses + 1, 
                            total_lost = total_lost + ? 
                        WHERE user_id = ?""",
                     (amount, amount, user_id))
        
        c.execute("""INSERT INTO casino_games (user_id, bet_amount, game_type, result, multiplier)
                    VALUES (?, ?, 'slots', ?, ?)""", 
                 (user_id, amount, 'win' if multiplier > 0 else 'lose', multiplier))
        conn.commit()
        
        emoji_result = " | ".join(result)
        
        if multiplier > 1:
            result_text = f"🎉 JACKPOT! x{multiplier}!"
        elif multiplier == 1:
            result_text = "💫 Remboursé!"
        else:
            result_text = "💔 Perdu!"
        
        await update.message.reply_text(
            f"🎰 *MACHINE À SOUS*\n\n"
            f"[ {emoji_result} ]\n\n"
            f"{result_text}\n"
            f"💰 Mise: {format_money(amount)} $\n"
            f"💵 {'Gain' if multiplier > 0 else 'Perte'}: {format_money(gain) if multiplier > 0 else format_money(amount)} $",
            parse_mode='Markdown'
        )
        
    except Exception as e:
        logger.error(f"Erreur casino: {traceback.format_exc()}")
        await update.message.reply_text("❌ Une erreur est survenue.")

async def roulette(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        user_id = update.effective_user.id
        auto_register_user(user_id, update.effective_user.username, update.effective_user.first_name)
        
        player = get_player(user_id)
        if not player:
            await update.message.reply_text("❌ Erreur lors de la récupération de votre compte")
            return
        
        if len(context.args) < 2:
            await update.message.reply_text("❌ Format: /roulette [montant] [rouge/noir/vert]")
            return
        
        try:
            amount = float(context.args[0])
            if amount <= 0 or amount < 1000:
                await update.message.reply_text("❌ Montant minimum: 1 000 $")
                return
        except ValueError:
            await update.message.reply_text("❌ Montant invalide")
            return
        
        color = context.args[1].lower()
        if color not in ['rouge', 'noir', 'vert']:
            await update.message.reply_text("❌ Choisissez: rouge, noir ou vert")
            return
        
        if player[3] < amount:
            await update.message.reply_text(f"❌ Solde insuffisant. Vous avez {format_money(player[3])} $")
            return
        
        number = random.randint(0, 36)
        
        if number == 0:
            result_color = 'vert'
        elif number % 2 == 0:
            result_color = 'noir'
        else:
            result_color = 'rouge'
        
        if color == result_color:
            multiplier = 14 if color == 'vert' else 2
            win = True
        else:
            multiplier = 0
            win = False
        
        conn = get_db()
        if not conn:
            await update.message.reply_text("❌ Erreur de base de données")
            return
            
        c = conn.cursor()
        
        gain = amount * multiplier
        
        if win:
            c.execute("""UPDATE players 
                        SET balance = balance + ?, 
                            casino_wins = casino_wins + 1, 
                            total_earned = total_earned + ? 
                        WHERE user_id = ?""",
                     (gain, gain, user_id))
        else:
            c.execute("""UPDATE players 
                        SET balance = balance - ?, 
                            casino_losses = casino_losses + 1, 
                            total_lost = total_lost + ? 
                        WHERE user_id = ?""",
                     (amount, amount, user_id))
        
        c.execute("""INSERT INTO casino_games (user_id, bet_amount, game_type, result, multiplier)
                    VALUES (?, ?, 'roulette', ?, ?)""", 
                 (user_id, amount, 'win' if win else 'lose', multiplier))
        conn.commit()
        
        color_emoji = "🔴" if result_color == "rouge" else "⚫" if result_color == "noir" else "🟢"
        
        await update.message.reply_text(
            f"🎡 *ROULETTE*\n\n"
            f"Résultat: {number} {color_emoji}\n"
            f"Votre mise: {color}\n\n"
            f"{'🎉 GAGNÉ!' if win else '💔 PERDU!'}\n"
            f"💰 Mise: {format_money(amount)} $\n"
            f"💵 {'Gain' if win else 'Perte'}: {format_money(gain) if win else format_money(amount)} $",
            parse_mode='Markdown'
        )
        
    except Exception as e:
        logger.error(f"Erreur roulette: {traceback.format_exc()}")
        await update.message.reply_text("❌ Une erreur est survenue.")

# ==================== BANQUE ====================

async def bank(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        user_id = update.effective_user.id
        auto_register_user(user_id, update.effective_user.username, update.effective_user.first_name)
        
        player = get_player(user_id)
        if not player:
            await update.message.reply_text("❌ Erreur lors de la récupération de votre compte")
            return
        
        if not context.args:
            await update.message.reply_text("❌ Format: /bank [montant]")
            return
        
        try:
            amount = float(context.args[0])
            if amount <= 0:
                await update.message.reply_text("❌ Le montant doit être positif")
                return
        except ValueError:
            await update.message.reply_text("❌ Montant invalide")
            return
        
        if player[3] < amount:
            await update.message.reply_text(f"❌ Solde insuffisant. Vous avez {format_money(player[3])} $")
            return
        
        update_balance(user_id, -amount)
        update_balance(user_id, amount, bank=True)
        
        updated_player = get_player(user_id)
        
        await update.message.reply_text(
            f"✅ *{format_money(amount)} $* déposés en banque!\n"
            f"💵 Liquide: *{format_money(updated_player[3])} $*\n"
            f"🏦 Banque: *{format_money(updated_player[4])} $*",
            parse_mode='Markdown'
        )
        
    except Exception as e:
        logger.error(f"Erreur bank: {traceback.format_exc()}")
        await update.message.reply_text("❌ Une erreur est survenue.")

async def withdraw(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        user_id = update.effective_user.id
        auto_register_user(user_id, update.effective_user.username, update.effective_user.first_name)
        
        player = get_player(user_id)
        if not player:
            await update.message.reply_text("❌ Erreur lors de la récupération de votre compte")
            return
        
        if not context.args:
            await update.message.reply_text("❌ Format: /withdraw [montant]")
            return
        
        try:
            amount = float(context.args[0])
            if amount <= 0:
                await update.message.reply_text("❌ Le montant doit être positif")
                return
        except ValueError:
            await update.message.reply_text("❌ Montant invalide")
            return
        
        if player[4] < amount:
            await update.message.reply_text(f"❌ Solde banque insuffisant. Vous avez {format_money(player[4])} $")
            return
        
        update_balance(user_id, amount)
        update_balance(user_id, -amount, bank=True)
        
        updated_player = get_player(user_id)
        
        await update.message.reply_text(
            f"✅ *{format_money(amount)} $* retirés de la banque!\n"
            f"💵 Liquide: *{format_money(updated_player[3])} $*\n"
            f"🏦 Banque: *{format_money(updated_player[4])} $*",
            parse_mode='Markdown'
        )
        
    except Exception as e:
        logger.error(f"Erreur withdraw: {traceback.format_exc()}")
        await update.message.reply_text("❌ Une erreur est survenue.")

async def pay_fine(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        user_id = update.effective_user.id
        auto_register_user(user_id, update.effective_user.username, update.effective_user.first_name)
        
        player = get_player(user_id)
        if not player:
            await update.message.reply_text("❌ Erreur lors de la récupération de votre compte")
            return
        
        if not context.args:
            await update.message.reply_text("❌ Format: /payfine [ID_joueur]")
            return
        
        try:
            target_id = int(context.args[0])
        except ValueError:
            await update.message.reply_text("❌ ID de joueur invalide")
            return
        
        conn = get_db()
        if not conn:
            await update.message.reply_text("❌ Erreur de base de données")
            return
            
        c = conn.cursor()
        
        c.execute("SELECT fine_id, amount FROM fines WHERE user_id = ? AND paid = FALSE", (target_id,))
        fines = c.fetchall()
        
        if not fines:
            await update.message.reply_text("❌ Ce joueur n'a pas d'amende à payer")
            return
        
        fine_id, fine_amount = fines[0]
        
        if player[3] < fine_amount:
            await update.message.reply_text(f"❌ Solde insuffisant. L'amende est de {format_money(fine_amount)} $")
            return
        
        c.execute("UPDATE players SET balance = balance - ? WHERE user_id = ?", (fine_amount, user_id))
        c.execute("UPDATE fines SET paid = TRUE WHERE fine_id = ?", (fine_id,))
        conn.commit()
        
        await update.message.reply_text(
            f"✅ Amende de *{format_money(fine_amount)} $* payée pour le joueur {target_id}!",
            parse_mode='Markdown'
        )
        
    except Exception as e:
        logger.error(f"Erreur pay_fine: {traceback.format_exc()}")
        await update.message.reply_text("❌ Une erreur est survenue.")

async def classement(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        leaders = get_leaderboard(10)
        
        if not leaders:
            await update.message.reply_text("📊 Aucun joueur dans le classement")
            return
        
        ranking = "🏆 *CLASSEMENT DES PLUS RICHES* 🏆\n\n"
        
        for i, (user_id, username, first_name, balance, bank_balance, total) in enumerate(leaders, 1):
            medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
            name = first_name or username or str(user_id)
            ranking += f"{medal} *{escape_md(str(name))}*: {format_money(total)} $\n"
        
        await update.message.reply_text(ranking, parse_mode='Markdown')
        
    except Exception as e:
        logger.error(f"Erreur classement: {traceback.format_exc()}")
        await update.message.reply_text("❌ Une erreur est survenue.")

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    help_text = f"""
📚 *AIDE DU BOT BRAQUAGE* 📚

💰 *COMMANDES PRINCIPALES:*
• `/acc` - Voir un compte
• `/classement` - Top 10 des plus riches

🔫 *BRAQUAGES:*
• `/braquage <montant>` - Lancer/rejoindre
• `/cancelbraquage` - Annuler (créateur)
• Durée: 5 min | 2-6 joueurs
• Réussite: 70% | Gain: x2 | Perte: x2

🐴 *COURSES DE CHEVAUX:*
• `/coursedechevaux` - Lancer une course
• `/cheval <numéro> <montant>` - Parier
• `/cancelcourse` - Annuler la course
• Durée: 3 min | Max 10 joueurs
• Le gagnant remporte tout!

🎯 *VOLS:*
• `/rob` - Voler (répondre au message)
• Réussite: 15% | Gain: 5-20%
• Échec: 1 000 000 $ d'amende

💸 *TRANSFERTS:*
• `/pay <montant>` - Donner de l'argent

🎰 *CASINO:*
• `/casino <montant>` - Machine à sous
• `/roulette <montant> <couleur>` - Roulette

🏦 *BANQUE:*
• `/bank <montant>` - Déposer
• `/withdraw <montant>` - Retirer

⚖️ */payfine <ID>* - Payer une amende
    """
    await update.message.reply_text(help_text, parse_mode='Markdown')

async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    logger.error(f"Exception: {context.error}")
    logger.error(traceback.format_exc())
    
    try:
        if update and update.effective_message:
            await update.effective_message.reply_text(
                "❌ Une erreur est survenue. Le bot continue de fonctionner."
            )
    except:
        pass

def main():
    try:
        global db_conn
        db_conn = init_db()
        
        if not db_conn:
            print("❌ Erreur: Impossible d'initialiser la base de données")
            return
        
        application = Application.builder().token("8134429333:AAHkJKvi3_JM6Ipa23DoCg8F4fk4liKfDyQ").build()
        
        # Commandes principales
        application.add_handler(CommandHandler("start", start))
        application.add_handler(CommandHandler("help", help_command))
        application.add_handler(CommandHandler("acc", account))
        application.add_handler(CommandHandler("classement", classement))
        
        # Braquages
        application.add_handler(CommandHandler("braquage", braquage))
        application.add_handler(CommandHandler("cancelbraquage", cancel_braquage_command))
        
        # Vols et transferts
        application.add_handler(CommandHandler("rob", rob))
        application.add_handler(CommandHandler("pay", pay))
        
        # Course de chevaux
        application.add_handler(CommandHandler("coursedechevaux", course_de_chevaux))
        application.add_handler(CommandHandler("cheval", cheval))
        application.add_handler(CommandHandler("cancelcourse", cancel_course_command))
        
        # Casino
        application.add_handler(CommandHandler("casino", casino))
        application.add_handler(CommandHandler("roulette", roulette))
        
        # Banque
        application.add_handler(CommandHandler("bank", bank))
        application.add_handler(CommandHandler("withdraw", withdraw))
        
        # Amendes
        application.add_handler(CommandHandler("payfine", pay_fine))
        
        application.add_error_handler(error_handler)
        
        print("🤖 Bot Braquage + Courses de Chevaux démarré avec succès!")
        print("✅ Toutes les fonctionnalités sont opérationnelles")
        
        application.run_polling(allowed_updates=Update.ALL_TYPES)
        
    except Exception as e:
        logger.error(f"Erreur fatale: {traceback.format_exc()}")
        print(f"❌ Erreur: {e}")

if __name__ == '__main__':
    main()
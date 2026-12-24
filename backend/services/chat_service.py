from sqlalchemy.orm import Session
from fastapi import HTTPException, status
from models.chat_model import ChatSession, Message
from schemas.chat_schema import ChatCreate, ChatUpdate, MessageCreate

class ChatService:
    def __init__(self, db: Session):
        self.db = db

    def create_chat_session(self, user_id: int, chat_in: ChatCreate) -> ChatSession:
        new_chat = ChatSession(
            user_id=user_id,
            title=chat_in.title if chat_in.title else "Obrolan Baru",
            subject=chat_in.subject,
            grade=chat_in.grade
        )
        self.db.add(new_chat)
        self.db.commit()
        self.db.refresh(new_chat)
        return new_chat

    def get_user_chats(self, user_id: int):
        return self.db.query(ChatSession).filter(ChatSession.user_id == user_id).order_by(ChatSession.updated_at.desc()).all()

    def get_chat_session(self, chat_id: str, user_id: int) -> ChatSession:
        chat = self.db.query(ChatSession).filter(ChatSession.id == chat_id, ChatSession.user_id == user_id).first()
        if not chat:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat tidak ditemukan")
        return chat

    def update_chat_session(self, chat_id: str, user_id: int, chat_in: ChatUpdate) -> ChatSession:
        chat = self.get_chat_session(chat_id, user_id)
        if chat_in.title is not None:
            chat.title = chat_in.title
        if chat_in.subject is not None:
            chat.subject = chat_in.subject
        if chat_in.grade is not None:
            chat.grade = chat_in.grade
        self.db.commit()
        self.db.refresh(chat)
        return chat

    def delete_chat_session(self, chat_id: str, user_id: int):
        chat = self.get_chat_session(chat_id, user_id)
        self.db.delete(chat)
        self.db.commit()

    def delete_all_user_chats(self, user_id: int):
        chats = self.db.query(ChatSession).filter(ChatSession.user_id == user_id).all()
        for chat in chats:
            self.db.delete(chat)
        self.db.commit()

    def get_messages(self, chat_id: str, user_id: int):
        chat = self.get_chat_session(chat_id, user_id)
        return self.db.query(Message).filter(Message.chat_id == chat.id).order_by(Message.timestamp.asc()).all()

    def _save_user_and_load_history(self, chat_id: str, user_id: int, msg_in: MessageCreate):
        import re
        from datetime import datetime
        from rag import MAX_HISTORY_MESSAGES

        chat = self.get_chat_session(chat_id, user_id)
        grade = msg_in.grade or chat.grade
        subject = msg_in.subject or chat.subject
        user_question = msg_in.question

        print(f"Menerima pertanyaan di chat {chat_id}: {user_question}")

        saved_text = (
            f"[attachment: {msg_in.attachment}]\n{user_question}"
            if msg_in.attachment and not user_question.startswith("[attachment:")
            else user_question
        )
        user_msg = Message(chat_id=chat.id, sender="user", text=saved_text)
        self.db.add(user_msg)
        chat.updated_at = datetime.utcnow()
        self.db.commit()
        self.db.refresh(user_msg)

        # Batasi Context Window Riwayat Chat: hanya ambil 6 pesan terakhir sebelum pesan saat ini
        past_messages = (
            self.db.query(Message)
            .filter(Message.chat_id == chat.id, Message.id != user_msg.id)
            .order_by(Message.timestamp.desc(), Message.id.desc())
            .limit(MAX_HISTORY_MESSAGES)
            .all()
        )
        past_messages.reverse()

        history_messages = [
            {
                "role": "user" if msg.sender == "user" else "assistant",
                "content": re.sub(r"^\[attachment:\s*[^\]]+\]\n?", "", msg.text),
            }
            for msg in past_messages
        ]

        attachment = msg_in.attachment
        if not attachment:
            for msg in reversed(past_messages):
                match = re.search(r"^\[attachment:\s*([^\]]+)\]", msg.text)
                if match:
                    attachment = match.group(1).strip()
                    break

        clean_query = re.sub(r"^\[attachment:\s*[^\]]+\]\n?", "", user_msg.text).strip()
        if not clean_query:
            clean_query = f"Tolong kerjakan dan jelaskan soal pada file {attachment}."

        return chat, user_msg, grade, subject, attachment, clean_query, history_messages

    def send_message(self, chat_id: str, user_id: int, msg_in: MessageCreate) -> dict:
        chat, user_msg, grade, subject, attachment, clean_query, history_messages = (
            self._save_user_and_load_history(chat_id, user_id, msg_in)
        )
        return self.generate_ai_reply(
            chat,
            user_msg,
            grade,
            subject,
            attachment=attachment,
            use_rag=msg_in.use_rag,
            search_method=msg_in.search_method,
            use_reranking=msg_in.use_reranking,
            clean_query=clean_query,
            history_messages=history_messages,
        )

    def stream_message(self, chat_id: str, user_id: int, msg_in: MessageCreate):
        """Menyimpan pesan user, men-stream token jawaban AI (Module 08), lalu menyimpan balasan utuh ke DB."""
        from rag import SMA_MATH_SYSTEM_PROMPT, generate_answer_stream

        chat, _user_msg, grade, subject, attachment, clean_query, history_messages = (
            self._save_user_and_load_history(chat_id, user_id, msg_in)
        )
        target_chat_id = chat.id
        target_user_id = chat.user_id

        def token_generator():
            collected = []
            try:
                for chunk in generate_answer_stream(
                    query=clean_query,
                    system_instruction=SMA_MATH_SYSTEM_PROMPT,
                    history_messages=history_messages,
                    grade=grade,
                    subject=subject,
                    user_id=target_user_id,
                    attachment=attachment,
                    use_rag=msg_in.use_rag,
                    search_method=msg_in.search_method,
                    use_reranking=msg_in.use_reranking,
                    chat_id=target_chat_id,
                ):
                    collected.append(chunk)
                    yield chunk
            except Exception as e:
                print(f"Error saat streaming jawaban AI: {e}")
                fallback = (
                    "\n\nMaaf, terjadi kesalahan saat menghubungi layanan AI. Pastikan Ollama berjalan."
                    if collected
                    else "Maaf, terjadi kesalahan saat menghubungi layanan AI. Pastikan Ollama berjalan."
                )
                # Jangan masukkan pesan fallback error ke collected agar tidak mencemari riwayat multi-turn di DB
                yield fallback
            finally:
                full_reply = "".join(collected).strip()
                if full_reply:
                    try:
                        ai_msg = Message(chat_id=target_chat_id, sender="ai", text=full_reply)
                        self.db.add(ai_msg)
                        self.db.commit()
                    except Exception as db_err:
                        print(f"Gagal menyimpan balasan streaming ke DB: {db_err}")
                        self.db.rollback()

        return token_generator()

    def generate_ai_reply(
        self,
        chat: ChatSession,
        user_msg: Message,
        grade: str,
        subject: str,
        attachment: str = None,
        use_rag: bool = True,
        search_method: str = "hybrid",
        use_reranking: bool = True,
        clean_query: str = None,
        history_messages: list = None,
    ) -> dict:
        import re
        from rag import MAX_HISTORY_MESSAGES, SMA_MATH_SYSTEM_PROMPT, generate_answer

        if history_messages is None:
            past_messages = (
                self.db.query(Message)
                .filter(Message.chat_id == chat.id, Message.id != user_msg.id)
                .order_by(Message.timestamp.desc())
                .limit(MAX_HISTORY_MESSAGES)
                .all()
            )
            past_messages.reverse()
            history_messages = [
                {
                    "role": "user" if msg.sender == "user" else "assistant",
                    "content": re.sub(r"^\[attachment:\s*[^\]]+\]\n?", "", msg.text),
                }
                for msg in past_messages
            ]
            if not attachment:
                for msg in reversed(past_messages):
                    match = re.search(r"^\[attachment:\s*([^\]]+)\]", msg.text)
                    if match:
                        attachment = match.group(1).strip()
                        break

        if clean_query is None:
            clean_query = re.sub(r"^\[attachment:\s*[^\]]+\]\n?", "", user_msg.text).strip()
            if not clean_query:
                clean_query = f"Tolong kerjakan dan jelaskan soal pada file {attachment}."

        try:
            ai_response = generate_answer(
                query=clean_query,
                system_instruction=SMA_MATH_SYSTEM_PROMPT,
                history_messages=history_messages,
                grade=grade,
                subject=subject,
                user_id=chat.user_id,
                attachment=attachment,
                use_rag=use_rag,
                search_method=search_method,
                use_reranking=use_reranking,
                chat_id=chat.id,
            )
        except Exception as e:
            error_msg = str(e)
            print(f"Error saat memproses pertanyaan: {e}")
            status_code = status.HTTP_429_TOO_MANY_REQUESTS if "rate_limit_exceeded" in error_msg.lower() or "429" in error_msg else status.HTTP_500_INTERNAL_SERVER_ERROR
            raise HTTPException(
                status_code=status_code, 
                detail="Batas penggunaan API terlampaui. Harap tunggu beberapa saat sebelum mencoba lagi." if status_code == 429 else "Terjadi kesalahan saat memproses pertanyaan Anda."
            )

        ai_msg = Message(chat_id=chat.id, sender="ai", text=ai_response)
        self.db.add(ai_msg)
        self.db.commit()
        self.db.refresh(ai_msg)

        print(f"Jawaban AI sukses diproses dan disimpan.")
        
        return {
            "answer": ai_response,
            "user_message_id": user_msg.id,
            "ai_message_id": ai_msg.id
        }

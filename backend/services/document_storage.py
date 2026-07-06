"""Document Storage Service — manages uploaded financial documents."""

import hashlib
import logging
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# Storage base directory (should be configurable via environment)
DOCUMENT_STORAGE_BASE = Path(os.getenv("DOCUMENT_STORAGE_PATH", "./data/uploads"))


class DocumentStorageService:
    """Manages local filesystem storage for financial documents with user isolation."""

    def __init__(self):
        """Initialize storage directories."""
        self._ensure_storage_ready()

    def _ensure_storage_ready(self) -> None:
        """Create base storage directory if it doesn't exist."""
        DOCUMENT_STORAGE_BASE.mkdir(parents=True, exist_ok=True)
        logger.info(f"Document storage ready: {DOCUMENT_STORAGE_BASE}")

    def _get_user_storage_path(self, user_id: str) -> Path:
        """Get storage directory path for a user."""
        user_path = DOCUMENT_STORAGE_BASE / user_id
        user_path.mkdir(parents=True, exist_ok=True)
        return user_path

    def _sanitize_filename(self, filename: str) -> str:
        """Sanitize filename to prevent path traversal."""
        # Remove path separators and dangerous characters
        filename = filename.replace("\\", "_").replace("/", "_")
        filename = "".join(c for c in filename if c.isalnum() or c in ".-_")
        return filename[:255]  # Limit to 255 chars

    def _compute_file_hash(self, content: bytes) -> str:
        """Compute SHA256 hash of file content."""
        return hashlib.sha256(content).hexdigest()

    def store_document(
        self,
        user_id: str,
        filename: str,
        file_content: bytes,
        document_type: str,
    ) -> Dict[str, Any]:
        """
        Store a financial document for a user.

        Returns:
            {
                "file_id": unique file identifier,
                "file_path": relative path for reference,
                "file_size_bytes": size of stored file,
                "file_hash": SHA256 hash,
                "stored_at": ISO timestamp
            }
        """
        try:
            # Validate inputs
            if not user_id or not filename or not file_content:
                raise ValueError("user_id, filename, and file_content are required")

            if len(file_content) > 100 * 1024 * 1024:  # 100MB limit
                raise ValueError("File size exceeds 100MB limit")

            # Generate unique file ID
            file_id = str(uuid.uuid4())
            sanitized_name = self._sanitize_filename(filename)

            # Get user storage path
            user_path = self._get_user_storage_path(user_id)

            # Create document type subdirectory
            doc_type_path = user_path / document_type
            doc_type_path.mkdir(parents=True, exist_ok=True)

            # Store file with UUID prefix
            stored_filename = f"{file_id}_{sanitized_name}"
            file_path = doc_type_path / stored_filename

            # Write file
            with open(file_path, "wb") as f:
                f.write(file_content)

            # Compute hash and metadata
            file_hash = self._compute_file_hash(file_content)
            file_size = len(file_content)
            stored_at = datetime.utcnow().isoformat() + "Z"

            logger.info(
                f"Document stored: user={user_id}, file_id={file_id}, "
                f"size={file_size}, hash={file_hash}"
            )

            return {
                "file_id": file_id,
                "file_path": str(Path(user_id) / document_type / stored_filename),
                "file_size_bytes": file_size,
                "file_hash": file_hash,
                "stored_at": stored_at,
            }

        except Exception as exc:
            logger.error(f"Failed to store document for user {user_id}: {exc}")
            raise

    def retrieve_document(self, user_id: str, file_id: str) -> Optional[bytes]:
        """
        Retrieve stored document content for a user.

        Returns:
            File content bytes, or None if not found.
        """
        try:
            user_path = self._get_user_storage_path(user_id)

            # Search for file with matching UUID prefix across all doc types
            for doc_type_dir in user_path.iterdir():
                if not doc_type_dir.is_dir():
                    continue

                for file_path in doc_type_dir.glob(f"{file_id}_*"):
                    with open(file_path, "rb") as f:
                        content = f.read()
                    logger.info(f"Retrieved document: user={user_id}, file_id={file_id}")
                    return content

            logger.warning(f"Document not found: user={user_id}, file_id={file_id}")
            return None

        except Exception as exc:
            logger.error(f"Failed to retrieve document for user {user_id}: {exc}")
            return None

    def delete_document(self, user_id: str, file_id: str) -> bool:
        """
        Delete a stored document for a user.

        Returns:
            True if deletion successful, False otherwise.
        """
        try:
            user_path = self._get_user_storage_path(user_id)

            # Search for file with matching UUID prefix
            for doc_type_dir in user_path.iterdir():
                if not doc_type_dir.is_dir():
                    continue

                for file_path in doc_type_dir.glob(f"{file_id}_*"):
                    file_path.unlink()
                    logger.info(f"Deleted document: user={user_id}, file_id={file_id}")
                    return True

            logger.warning(f"Document not found for deletion: user={user_id}, file_id={file_id}")
            return False

        except Exception as exc:
            logger.error(f"Failed to delete document for user {user_id}: {exc}")
            return False

    def list_documents(self, user_id: str) -> list[Dict[str, Any]]:
        """
        List all stored documents for a user.

        Returns:
            List of document metadata dicts.
        """
        try:
            user_path = self._get_user_storage_path(user_id)
            documents = []

            for doc_type_dir in user_path.iterdir():
                if not doc_type_dir.is_dir():
                    continue

                doc_type = doc_type_dir.name

                for file_path in doc_type_dir.iterdir():
                    if file_path.is_file():
                        # Extract file_id from filename (UUID_originalname)
                        parts = file_path.name.split("_", 1)
                        file_id = parts[0] if len(parts) > 0 else None
                        original_name = parts[1] if len(parts) > 1 else file_path.name

                        stat = file_path.stat()
                        documents.append(
                            {
                                "file_id": file_id,
                                "document_type": doc_type,
                                "original_filename": original_name,
                                "file_size_bytes": stat.st_size,
                                "stored_at": datetime.fromtimestamp(stat.st_mtime).isoformat() + "Z",
                            }
                        )

            logger.info(f"Listed {len(documents)} documents for user {user_id}")
            return sorted(documents, key=lambda x: x["stored_at"], reverse=True)

        except Exception as exc:
            logger.error(f"Failed to list documents for user {user_id}: {exc}")
            return []

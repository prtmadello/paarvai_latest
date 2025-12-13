import json
import os
import sys
import uuid
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from api_service.app.db.session import SessionLocal, DATABASE_URL
from api_service.app.db.models import PersonDetails, PersonFaceEmbeddings, PersonRole

def load_embeddings_from_json(json_path: str):
    with open(json_path, 'r') as f:
        data = json.load(f)
    return data.get('embeddings', [])

def map_role(person_label: str) -> PersonRole:
    role_mapping = {
        'employee': PersonRole.employee,
        'customer': PersonRole.customer,
        'unknown': PersonRole.unknown
    }
    return role_mapping.get(person_label.lower(), PersonRole.unknown)

def load_embeddings_to_database(json_path: str = None):
    if json_path is None:
        workspace_root = Path(__file__).parent.parent
        json_path = str(Path(__file__).parent / "face_embeddings.json")
    
    if not os.path.exists(json_path):
        print(f"Error: JSON file not found at {json_path}")
        return False
    
    print(f"Loading embeddings from: {json_path}")
    
    embeddings_data = load_embeddings_from_json(json_path)
    
    if not embeddings_data:
        print("No embeddings found in JSON file")
        return False
    
    print(f"Found {len(embeddings_data)} embeddings to process")
    
    db = SessionLocal()
    try:
        processed = 0
        skipped = 0
        errors = 0
        
        for idx, emb_data in enumerate(embeddings_data, 1):
            try:
                person_name = emb_data.get('person_name', 'Unknown')
                status = emb_data.get('status', 'active')
                person_label = emb_data.get('person_label', 'unknown')
                embedding = emb_data.get('embedding', [])
                
                if not embedding:
                    print(f"[{idx}/{len(embeddings_data)}] Skipping {person_name}: No embedding data")
                    skipped += 1
                    continue
                
                # Convert embedding to list of floats
                embedding_vector = [float(x) for x in embedding]
                
                # Check if person already exists
                person = db.query(PersonDetails).filter(
                    PersonDetails.person_name == person_name
                ).first()
                
                if not person:
                    # Create new person
                    person = PersonDetails(
                        id=uuid.uuid4(),
                        person_name=person_name,
                        role=map_role(person_label),
                        status=status,
                        created_at=datetime.utcnow(),
                        updated_at=datetime.utcnow()
                    )
                    db.add(person)
                    db.flush()  # Get the person ID
                    print(f"[{idx}/{len(embeddings_data)}] Created person: {person_name} (ID: {person.id})")
                else:
                    # Update existing person
                    person.status = status
                    person.role = map_role(person_label)
                    person.updated_at = datetime.utcnow()
                    print(f"[{idx}/{len(embeddings_data)}] Updated person: {person_name} (ID: {person.id})")
                
                # Create face embedding record
                face_embedding = PersonFaceEmbeddings(
                    id=uuid.uuid4(),
                    person_id=person.id,
                    embedding_vector=embedding_vector,
                    created_at=datetime.utcnow()
                )
                db.add(face_embedding)
                
                processed += 1
                
                # Commit every 10 records to avoid large transactions
                if processed % 10 == 0:
                    db.commit()
                    print(f"  Committed {processed} embeddings...")
                
            except Exception as e:
                print(f"[{idx}/{len(embeddings_data)}] Error processing {emb_data.get('person_name', 'Unknown')}: {e}")
                errors += 1
                db.rollback()
                continue
        
        # Final commit
        db.commit()
    
        
        # Verify data
        total_persons = db.query(PersonDetails).count()
        total_embeddings = db.query(PersonFaceEmbeddings).count()
 
        return True
        
    except Exception as e:
        print(f"Fatal error: {e}")
        import traceback
        traceback.print_exc()
        db.rollback()
        return False
    finally:
        db.close()

if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description='Load face embeddings from JSON to database')
    parser.add_argument('--json', type=str, help='Path to face_embeddings.json file (default: workspace root)')
    parser.add_argument('--clear', action='store_true', help='Clear existing embeddings before loading (WARNING: deletes all data)')
    
    args = parser.parse_args()
    
    if args.clear:
        confirm = input("WARNING: This will delete all existing person data. Continue? (yes/no): ")
        if confirm.lower() == 'yes':
            db = SessionLocal()
            try:
                print("Clearing existing data...")
                db.query(PersonFaceEmbeddings).delete()
                db.query(PersonDetails).delete()
                db.commit()
                print("Existing data cleared.")
            except Exception as e:
                print(f"Error clearing data: {e}")
                db.rollback()
            finally:
                db.close()
        else:
            print("Cancelled.")
            sys.exit(0)
    
    success = load_embeddings_to_database(args.json)
    
    if success:
        print("\nEmbeddings loaded successfully!")
    else:
        print("\nFailed to load embeddings.")
        sys.exit(1)


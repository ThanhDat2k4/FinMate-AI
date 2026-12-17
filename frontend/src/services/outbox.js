let connection;

function open() {
  connection ??= new Promise((resolve, reject) => {
    const request = indexedDB.open('finmate-v5-outbox', 1);
    request.onupgradeneeded = () => {
      request.result.createObjectStore('entries', { keyPath: 'id' }).createIndex('owner', 'owner');
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  }).catch((error) => {
    connection = undefined;
    throw error;
  });
  return connection;
}

async function transact(mode, action) {
  const db = await open();
  return new Promise((resolve, reject) => {
    const transaction = db.transaction('entries', mode);
    const request = action(transaction.objectStore('entries'));
    transaction.oncomplete = () => resolve(request.result);
    transaction.onabort = transaction.onerror = () => reject(transaction.error);
  });
}

export async function pending(owner) {
  const rows = await transact('readonly', (store) => store.index('owner').getAll(owner));
  return rows.sort((a, b) => a.createdAt - b.createdAt);
}

export const storeEntry = (entry) => transact('readwrite', (store) => store.put(entry));
export const removeEntry = (id) => transact('readwrite', (store) => store.delete(id));

export async function claimEntry(entry, expectedState) {
  const db = await open();
  return new Promise((resolve, reject) => {
    const transaction = db.transaction('entries', 'readwrite');
    const store = transaction.objectStore('entries');
    const request = store.get(entry.id);
    let claimed = false;
    request.onsuccess = () => {
      const current = request.result;
      if (current?.owner === entry.owner && current.state === expectedState) {
        store.put({ ...current, state: 'sending' });
        claimed = true;
      }
    };
    transaction.oncomplete = () => resolve(claimed);
    transaction.onerror = transaction.onabort = () => reject(transaction.error);
  });
}

export function newEntry(owner, kind, data) {
  return { id: crypto.randomUUID(), owner, kind, data, createdAt: Date.now(), state: 'pending' };
}

import { useState } from 'react'

// useState that survives unmounting (page switches) and refresh; per browser tab (sessionStorage) unless storage = localStorage
export default function usePersistentState(key, initialValue, storage = sessionStorage) {
  const [value, setValue] = useState(() => {
    const stored = storage.getItem(key)
    return stored === null ? initialValue : JSON.parse(stored)
  })

  const setPersistentValue = (next) => {
    setValue(next)
    storage.setItem(key, JSON.stringify(next))
  }

  return [value, setPersistentValue]
}

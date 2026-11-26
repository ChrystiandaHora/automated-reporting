import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { api, type ProjetoAtualizacao } from '../api'
import { useToastStore } from './toast'

const INTERVALO_MS = 60_000
const INTERVALO_ATUALIZANDO_MS = 3_000
const ADIAMENTO_MS = 4 * 60 * 60 * 1000
const CHAVE_ADIADA = 'nexus-atualizacao-adiada'

interface Adiamento { commit: string | null; ate: number }

function lerAdiamento(): Adiamento | null {
  try {
    return JSON.parse(localStorage.getItem(CHAVE_ADIADA) ?? 'null')
  } catch {
    return null
  }
}

export const useAtualizacaoStore = defineStore('atualizacao', () => {
  const status = ref<ProjetoAtualizacao | null>(null)
  const adiamento = ref<Adiamento | null>(lerAdiamento())
  const agora = ref(Date.now())
  let commitCarregado: string | null = null
  let timer: number | null = null
  let ativo = false

  const atualizando = computed(() =>
    status.value?.estado === 'solicitado' || status.value?.estado === 'atualizando'
  )

  const mostrarAviso = computed(() => {
    const s = status.value
    if (!s?.has_update) return false
    if (atualizando.value) return true
    const a = adiamento.value
    // "Mais tarde" vale até o prazo ou até chegar um commit mais novo
    return !a || a.commit !== s.commit_remoto || agora.value >= a.ate
  })

  async function consultar() {
    try {
      const novo = await api.projeto.verificarAtualizacao()
      status.value = novo
      commitCarregado ??= novo.commit_local
      if (novo.estado === 'ocioso' && novo.commit_local && novo.commit_local !== commitCarregado) {
        window.location.reload()
      }
    } catch {
      // Backend fora do ar (é esperado durante o rebuild): mantém o último estado
    }
    agora.value = Date.now()
  }

  async function ciclo() {
    if (timer !== null) clearTimeout(timer)
    await consultar()
    if (!ativo) return
    if (timer !== null) clearTimeout(timer)
    timer = window.setTimeout(ciclo, atualizando.value ? INTERVALO_ATUALIZANDO_MS : INTERVALO_MS)
  }

  function iniciar() {
    ativo = true
    ciclo()
  }

  function parar() {
    ativo = false
    if (timer !== null) clearTimeout(timer)
    timer = null
  }

  async function atualizarAgora() {
    try {
      await api.projeto.atualizar()
    } catch (e: any) {
      useToastStore().addToast(`Não foi possível atualizar: ${e.response?.data?.detail ?? e.message}`, 'error')
    }
    await ciclo()
  }

  function adiar() {
    const novo = { commit: status.value?.commit_remoto ?? null, ate: Date.now() + ADIAMENTO_MS }
    adiamento.value = novo
    agora.value = Date.now()
    localStorage.setItem(CHAVE_ADIADA, JSON.stringify(novo))
  }

  return { status, atualizando, mostrarAviso, iniciar, parar, atualizarAgora, adiar }
})

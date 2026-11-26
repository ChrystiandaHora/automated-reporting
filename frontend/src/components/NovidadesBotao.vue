<template>
  <span class="inline-flex items-center">
    <button
      class="relative inline-flex size-[34px] cursor-pointer items-center justify-center rounded-full border bg-card transition-all duration-200"
      :class="temNaoVista ? 'border-primary text-primary' : 'border-border-strong text-muted-foreground hover:border-primary hover:text-foreground'"
      @click="abrir"
      :aria-label="temNaoVista ? 'Novidades: há itens não vistos' : 'Novidades'"
      title="Novidades"
    >
      <i class="fa-solid fa-bullhorn" aria-hidden="true"></i>
      <span v-if="temNaoVista" class="absolute -top-0.5 -right-0.5 size-2.5 rounded-full bg-primary"></span>
    </button>

    <BaseModal v-if="aberto" size="auto" labelledby="novidades-titulo" class="max-h-[80vh] w-[95vw] max-w-140" @close="aberto = false">
      <div class="flex items-center justify-between border-b-2 border-primary pb-3">
        <h2 id="novidades-titulo" class="text-base font-extrabold text-foreground">Novidades</h2>
        <button class="cursor-pointer rounded-sm border border-border-strong bg-transparent px-2 py-0.5 text-muted-foreground hover:border-canvas-danger hover:bg-canvas-danger hover:text-white" @click="aberto = false" aria-label="Fechar novidades">
          <i class="fa-solid fa-xmark" aria-hidden="true"></i>
        </button>
      </div>

      <StateMessage v-if="!store.status" type="loading">Carregando…</StateMessage>
      <StateMessage v-else-if="!grupos.length" type="empty">
        {{ store.status.atualizador_ativo
          ? 'Nenhuma novidade registrada.'
          : 'O serviço de atualização não está instalado. Rode ./atualizador/instalar.sh nesta máquina.' }}
      </StateMessage>

      <div v-else class="flex flex-col gap-4 overflow-y-auto">
        <StateMessage v-if="!store.status.atualizador_ativo" type="error">
          O serviço de atualização está parado; a lista pode estar desatualizada.
        </StateMessage>
        <StateMessage v-else-if="store.status.falha_consulta" type="error">
          Sem acesso ao repositório remoto; a lista pode estar desatualizada.
        </StateMessage>
        <section v-for="grupo in grupos" :key="grupo.dia" class="flex flex-col gap-2">
          <h3 class="text-xs font-bold tracking-[0.04em] text-subtle-foreground uppercase">{{ grupo.dia }}</h3>
          <article v-for="n in grupo.itens" :key="n.hash" class="flex flex-col gap-1.5 rounded-md border border-border-strong px-3 py-2.5">
            <div class="flex flex-wrap items-center gap-2">
              <BaseBadge :variant="n.tipo === 'feat' ? 'green' : 'orange'">{{ n.tipo === 'feat' ? 'Novidade' : 'Correção' }}</BaseBadge>
              <BaseBadge v-if="n.escopo" variant="gray">{{ n.escopo }}</BaseBadge>
              <BaseBadge v-if="!n.instalado" variant="blue">Na próxima atualização</BaseBadge>
            </div>
            <strong class="break-words">{{ n.titulo }}</strong>
            <p v-if="n.corpo" class="text-[0.82rem] leading-normal break-words whitespace-pre-line text-muted-foreground">{{ n.corpo }}</p>
          </article>
        </section>
      </div>

      <template v-if="store.status?.has_update" #actions>
        <BaseButton
          size="sm"
          variant="primary"
          :disabled="store.atualizando || !store.status.atualizador_ativo || !!store.status.bloqueio"
          :title="store.status.bloqueio ?? undefined"
          @click="store.atualizarAgora()"
        >{{ store.atualizando ? 'Atualizando…' : 'Atualizar agora' }}</BaseButton>
      </template>
    </BaseModal>
  </span>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { useAtualizacaoStore } from '../stores/atualizacao'
import type { Novidade } from '../api'
import BaseModal from './ui/BaseModal.vue'
import BaseBadge from './ui/BaseBadge.vue'
import BaseButton from './ui/BaseButton.vue'
import StateMessage from './ui/StateMessage.vue'

const CHAVE_VISTAS = 'nexus-novidades-vistas'

const store = useAtualizacaoStore()
const aberto = ref(false)
const vista = ref(localStorage.getItem(CHAVE_VISTAS))

const maisRecente = computed(() => store.status?.novidades[0]?.hash ?? null)
const temNaoVista = computed(() => !!maisRecente.value && maisRecente.value !== vista.value)

const grupos = computed(() => {
  const porDia = new Map<string, Novidade[]>()
  for (const n of store.status?.novidades ?? []) {
    const dia = new Date(n.data).toLocaleDateString('pt-BR', { day: '2-digit', month: 'long', year: 'numeric' })
    porDia.set(dia, [...(porDia.get(dia) ?? []), n])
  }
  return [...porDia].map(([dia, itens]) => ({ dia, itens }))
})

function abrir() {
  aberto.value = true
}

// Também marca como vista a que chegar com o painel aberto
watch([aberto, maisRecente], ([estaAberto, hash]) => {
  if (!estaAberto || !hash) return
  vista.value = hash
  localStorage.setItem(CHAVE_VISTAS, hash)
})

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape') aberto.value = false
}
watch(aberto, v => {
  if (v) document.addEventListener('keydown', onKeydown)
  else document.removeEventListener('keydown', onKeydown)
})
onUnmounted(() => document.removeEventListener('keydown', onKeydown))
</script>

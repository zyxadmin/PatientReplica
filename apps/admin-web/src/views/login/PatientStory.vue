<script setup lang="ts">
import { Cpu } from '@element-plus/icons-vue'
import { ElIcon } from 'element-plus'

const trajectories = [
  { name: 'A', y: 185, path: 'M464 295 C530 278 506 231 593 232 S641 178 716 185' },
  { name: 'B', y: 255, path: 'M464 295 C533 265 580 295 624 275 S682 247 716 255' },
  { name: 'C', y: 337, path: 'M464 295 C525 307 560 360 628 346 S678 329 716 337' },
]
</script>

<template>
  <section class="story" aria-label="患者病程推演平台">
    <div class="composition">
      <div class="intro">
        <span class="tag">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M1 12h5L10 2l5 20 3-10h5" />
          </svg>
          PATIENTREPLICA
        </span>
        <h2>患者病程推演<span>平台</span></h2>
        <p>生成式大模型学习真实患者病程，<br />推演个体健康轨迹，模拟不同治疗方案的结局。</p>
      </div>

      <div class="diagram">
        <img src="@/assets/digital-patient.webp" alt="" />
        <svg
          viewBox="0 0 836 490"
          role="img"
          aria-label="历史病程经生成式大模型推演，分出三条不同治疗方案下的模拟健康轨迹"
        >
          <text x="70" y="140">历史病程</text>
          <text x="600" y="140">干预结局模拟</text>
          <g class="events" stroke="currentColor" stroke-width="2.5" fill="none">
            <path d="M66 191h-6v34h30v-34h-6m-17-4h16v8H67zM68 206h14m-14 9h9" />
            <path d="M133 208h14l5-15 9 30 6-15h12" />
            <path d="M220 207l17-17a10 10 0 0 1 14 14l-17 17a10 10 0 0 1-14-14Zm9-8 14 14" />
          </g>
          <path class="history" d="M-12 284 C67 263 80 294 155 278 S318 301 464 295" />
          <g v-for="x in [75, 155, 235]" :key="x" class="milestone">
            <path :d="'M' + x + ' 234v44'" stroke="currentColor" opacity=".65" />
            <circle :cx="x" cy="278" r="6" />
          </g>
          <g v-for="line in trajectories" :key="line.name" :class="'route-' + line.name">
            <path :d="line.path" class="future" />
            <circle cx="716" :cy="line.y" r="6" />
            <text x="736" :y="line.y + 8" class="option">方案 {{ line.name }}</text>
          </g>
          <circle cx="464" cy="295" r="7" />
        </svg>
        <span class="model"
          ><ElIcon><Cpu /></ElIcon>生成式大模型</span
        >
      </div>
    </div>
    <svg class="waves" viewBox="0 0 836 200" preserveAspectRatio="none" aria-hidden="true">
      <path
        v-for="i in 22"
        :key="i"
        :d="`M-10 ${i * 3} C245 ${220 - i * 6} 315 ${70 + i * 10} 540 ${80 + i * 3} S765 ${i * 3 - 20} 860 ${i * 3 + 10}`"
      />
    </svg>
  </section>
</template>

<style scoped lang="scss">
.story {
  --glow: #5bf9fa;
  --sky: #70d5ff;
  --ice: #b8f4ff;
  position: relative;
  isolation: isolate;
  overflow: hidden;
  display: grid;
  align-items: center;
  color: #f4faff;
  background:
    radial-gradient(ellipse at 95% 9%, #075477, transparent 48%),
    radial-gradient(ellipse at 0% 96%, #064c68, transparent 43%), #061731;
}
.composition {
  width: min(100%, max(550px, 91vh), 1080px);
  margin: 0 auto;
  container-type: inline-size;
  padding-block: min(6%, 5vh) min(11%, 10vh);
}
.intro {
  padding-left: 10.5%;
}
.tag,
.model {
  display: inline-flex;
  align-items: center;
  gap: 1.2cqw;
}
.tag {
  padding: 0.55cqw 2cqw;
  border-radius: var(--radius-badge);
  border: 1px solid color-mix(in srgb, var(--sky) 55%, transparent);
  background: color-mix(in srgb, var(--sky) 8%, transparent);
  color: var(--ice);
  font-size: 2.3cqw;
  letter-spacing: 0.06em;
  svg {
    width: 2.7cqw;
    stroke: currentColor;
    stroke-width: 2;
    fill: none;
  }
}
h2 {
  margin: 3cqw 0 1cqw;
  color: inherit;
  font-size: 7.5cqw;
  line-height: 1.24;
  letter-spacing: 0.025em;
  font-weight: 700;
  span {
    color: var(--ice);
  }
}
p {
  font-size: max(14px, 2.9cqw);
  line-height: 1.65;
  color: var(--ice);
}
.diagram {
  position: relative;
  margin-top: 1cqw;
  img {
    position: absolute;
    left: 23%;
    width: 45%;
    mix-blend-mode: screen;
    mask-image: linear-gradient(black 72%, transparent 96%);
  }
  svg {
    display: block;
    width: 100%;
    position: relative;
    stroke-linejoin: round;
    stroke-linecap: round;
  }
  text {
    fill: currentColor;
    font: 600 27px var(--font-ui);
  }
  .option {
    fill: #f4faff;
    font: 500 23px var(--font-ui);
  }
}
.model {
  position: absolute;
  left: 48%;
  transform: translateX(-50%);
  bottom: 5%;
  font-size: 3cqw;
  font-weight: 600;
  .el-icon {
    font-size: 5cqw;
    color: var(--ice);
  }
}
.history,
.future {
  fill: none;
  stroke-width: 2.5;
}
.history {
  stroke: var(--glow);
  filter: drop-shadow(0 0 5px var(--sky));
}
.milestone,
.route-A {
  color: var(--glow);
}
.route-B {
  color: var(--sky);
}
.route-C {
  color: #c1adff;
}
circle {
  fill: currentColor;
  filter: drop-shadow(0 0 8px currentColor);
}
.future {
  stroke: currentColor;
  stroke-dasharray: 6 7;
}
@media (prefers-reduced-motion: no-preference) {
  .future {
    animation: simulate 3s linear infinite;
  }
}
@keyframes simulate {
  to {
    stroke-dashoffset: -52;
  }
}
.waves {
  position: absolute;
  z-index: -1;
  inset: auto 0 0;
  width: 100%;
  height: 21%;
  stroke: var(--sky);
  stroke-width: 0.7;
  opacity: 0.34;
  fill: none;
}
</style>
